"""合成服务测试：字幕抽取/时间轴 + 真实 ffmpeg 拼接烧录。

时间轴部分是纯函数，随时可测；拼接部分需要 ffmpeg，环境缺失时跳过而不是失败
（否则 CI 上会因环境问题误报成业务缺陷）。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.ffmpeg import ffmpeg_available, run_ffmpeg
from app.models.asset import Storyboard
from app.models.drama import Drama, Episode
from app.models.task import Asset
from app.services import compose as compose_mod
from app.services.compose import (
    Segment,
    build_ass,
    build_cues,
    compose_episode,
    extract_dialogue,
    local_file_for_url,
)

requires_ffmpeg = pytest.mark.skipif(
    not ffmpeg_available(), reason="环境无 ffmpeg，跳过真实合成测试"
)


def test_extract_dialogue_keeps_document_order() -> None:
    """台词与旁白按文中出现顺序抽取，丢掉纯画面描述。"""
    description = (
        "【镜头1】林小雨独坐工位，抬头。林小雨说：「这份方案我改到第五版了。」"
        "【镜头2】张总摔下文件。旁白：那一夜，她第一次想要辞职。"
    )
    assert extract_dialogue(description) == [
        "这份方案我改到第五版了。",
        "那一夜，她第一次想要辞职。",
    ]


def test_extract_dialogue_handles_empty_and_plain_description() -> None:
    """没有台词/旁白时返回空列表，不能把画面描述当字幕。"""
    assert extract_dialogue("【镜头1】纯空镜，雨落窗棂。") == []
    assert extract_dialogue("") == []


def test_build_cues_aligns_segment_boundaries() -> None:
    """段末不能因句末停顿把游标推过段界，否则后续字幕持续滞后。"""
    segments = [
        Segment(1, 1, Path("a.mp4"), 4.0, ["第一句台词。", "第二句旁白也在这里。"]),
        Segment(2, 2, Path("b.mp4"), 5.0, ["第三句台词。"]),
    ]
    cues = build_cues(segments)

    assert len(cues) == 3
    assert cues[0].start == pytest.approx(0.0)
    # 第一段的字幕不得越过 4 秒
    assert all(cue.end <= 4.0 + 1e-6 for cue in cues[:2])
    # 第二段字幕必须正好从 4 秒开始（与拼接后视频对齐）
    assert cues[2].start == pytest.approx(4.0)
    assert cues[2].end <= 9.0 + 1e-6


def test_build_cues_clamps_long_dialogue_into_segment() -> None:
    """台词字数远超段落时长时等比压缩，仍落在段内。"""
    long_line = "这是一句非常长的台词" * 6
    cues = build_cues([Segment(1, 1, Path("a.mp4"), 3.0, [long_line])])
    assert len(cues) == 1
    assert cues[0].end <= 3.0 + 1e-6
    assert cues[0].end > cues[0].start


def test_build_ass_has_style_and_dialogues() -> None:
    """ASS 要有合法头部、中文字体与逐条 Dialogue。"""
    cues = build_cues([Segment(1, 1, Path("a.mp4"), 4.0, ["你好世界。"])])
    ass = build_ass(cues, 1280, 720)

    assert "[Script Info]" in ass
    assert "PlayResX: 1280" in ass
    assert "Microsoft YaHei" in ass
    assert ass.count("Dialogue:") == 1
    assert "你好世界。" in ass


def test_build_ass_escapes_override_tags() -> None:
    """花括号是 ASS 覆写标签，必须转义掉，否则字幕会变成特效指令。"""
    ass = build_ass([], 1280, 720)
    assert "Dialogue:" not in ass

    from app.services.compose import _escape_ass

    assert "{" not in _escape_ass("a{b}c")
    assert "\n" not in _escape_ass("第一行\n第二行")


def test_local_file_for_url_only_accepts_static_prefix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """远端供应商地址不能参与本地拼接。"""
    monkeypatch.setattr(compose_mod, "storage_root", lambda: tmp_path)
    (tmp_path / "generated" / "video").mkdir(parents=True)
    local = tmp_path / "generated" / "video" / "1-r0.mp4"
    local.write_bytes(b"x")

    assert local_file_for_url("/static/generated/video/1-r0.mp4") == local
    assert local_file_for_url("https://cdn.example.com/a.mp4") is None
    assert local_file_for_url("/static/generated/video/missing.mp4") is None
    assert local_file_for_url(None) is None


def _make_clip(path: Path, color: str, seconds: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    result = run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            f"color=c={color}:s=640x360:d={seconds}:r=24",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        timeout=60,
    )
    assert result.ok, result.tail()


async def _seed_episode(
    factory: async_sessionmaker[AsyncSession], storage: Path, clips: list[tuple[str, int]]
) -> tuple[int, int]:
    """建剧集+分集+分镜，把预生成片段写到 storage 并挂到分镜上。"""
    async with factory() as session:
        drama = Drama(title="合成测试剧")
        session.add(drama)
        await session.flush()
        ep = Episode(
            drama_id=drama.id,
            episode_number=1,
            title="第一集",
            script_content="剧本正文",
        )
        session.add(ep)
        await session.flush()
        for index, (url, duration) in enumerate(clips, start=1):
            session.add(
                Storyboard(
                    episode_id=ep.id,
                    storyboard_number=index,
                    title=f"第{index}段",
                    duration=duration,
                    description=(
                        f"【镜头1】角色说：「第{index}段台词内容。」"
                        f"【镜头2】旁白：第{index}段的旁白。"
                    ),
                    video_url=url,
                    status="video_ready",
                )
            )
        await session.commit()
        return drama.id, ep.id


@requires_ffmpeg
async def test_compose_episode_concats_and_burns_subtitles(
    session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """端到端：两段视频拼接 → 时长相加 → 烧录字幕 → 回填分集与资产。"""
    monkeypatch.setattr(compose_mod, "storage_root", lambda: tmp_path)
    clips = [
        ("/static/generated/video/a.mp4", 2),
        ("/static/generated/video/b.mp4", 2),
    ]
    _make_clip(tmp_path / "generated" / "video" / "a.mp4", "0x203040", 2)
    _make_clip(tmp_path / "generated" / "video" / "b.mp4", "0x402030", 2)
    did, eid = await _seed_episode(session_factory, tmp_path, clips)

    async with session_factory() as session:
        result = await compose_episode(session, eid, attempt=0)

        assert result.segments == 2
        assert result.cues == 4
        assert result.missing == []
        assert result.relative == f"generated/compose/{eid}-r0.mp4"
        assert result.url == f"/static/{result.relative}"
        assert result.duration == pytest.approx(4.0, abs=0.3)
        assert (result.width, result.height) == (1280, 720)

    # 成片真实存在且是 mp4
    output = tmp_path / result.relative
    assert output.is_file() and output.stat().st_size > 0

    async with session_factory() as session:
        ep = await session.get(Episode, eid)
        assert ep is not None
        assert ep.video_url == result.url
        assert ep.status == "composed"
        asset = await session.scalar(
            select(Asset).where(Asset.episode_id == eid, Asset.category == "compose")
        )
        assert asset is not None and asset.type == "video"


@requires_ffmpeg
async def test_compose_episode_reports_missing_video(
    session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """有分镜但没视频时，缺失段落要被报告而不是静默跳过。"""
    monkeypatch.setattr(compose_mod, "storage_root", lambda: tmp_path)
    _make_clip(tmp_path / "generated" / "video" / "a.mp4", "0x203040", 2)
    clips = [("/static/generated/video/a.mp4", 2)]
    did, eid = await _seed_episode(session_factory, tmp_path, clips)

    async with session_factory() as session:
        board = Storyboard(
            episode_id=eid,
            storyboard_number=2,
            duration=5,
            description="还没生成视频的段落",
            video_url=None,
        )
        session.add(board)
        await session.commit()

    async with session_factory() as session:
        result = await compose_episode(session, eid, attempt=0)
        assert result.segments == 1
        assert result.missing == [2]


async def test_compose_without_videos_raises(
    session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """一段视频都没有时给出可操作提示。"""
    from app.services.compose import ComposeError

    monkeypatch.setattr(compose_mod, "storage_root", lambda: tmp_path)
    did, eid = await _seed_episode(session_factory, tmp_path, [("/static/x.mp4", 5)])

    async with session_factory() as session:
        with pytest.raises(ComposeError, match="还没有已生成视频的分镜"):
            await compose_episode(session, eid, attempt=0)
