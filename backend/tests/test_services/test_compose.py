"""合成服务测试：字幕抽取/时间轴 + 真实 ffmpeg 拼接烧录。

时间轴部分是纯函数，随时可测；拼接部分需要 ffmpeg，环境缺失时跳过而不是失败
（否则 CI 上会因环境问题误报成业务缺陷）。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.ffmpeg import ffmpeg_available, run_ffmpeg
from app.models.asset import Storyboard
from app.models.drama import Drama, Episode
from app.models.task import Asset, VideoMerge
from app.services import compose as compose_mod
from app.services.compose import (
    Segment,
    SubtitleCue,
    build_ass,
    build_cues,
    compose_episode,
    extract_dialogue,
    local_file_for_url,
)
from app.services.media_probe import probe_media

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


def test_storyboard_prompt_dialogue_matches_subtitle_extractor() -> None:
    """拆解提示词的对白范例必须能被字幕正则提取，防止提示词与合成层脱节。"""
    workspace = Path(__file__).resolve().parents[2] / "workspace"
    prompt_files = [
        workspace / "prompts" / "storyboard_breaker.md",
        workspace / "skills" / "storyboard-breaker" / "SKILL.md",
    ]
    for path in prompt_files:
        text = path.read_text(encoding="utf-8")
        assert "角色名说：「" in text, f"{path} 缺少带「说」字的对白格式"
        examples = [
            line.strip()
            for line in text.splitlines()
            if line.strip().startswith("【镜头") and "说：「" in line
        ]
        assert examples, f"{path} 缺少带「说」字的对白范例"
        for example in examples:
            assert extract_dialogue(example), f"{path} 的对白范例无法提取字幕: {example}"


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


def test_extract_spoken_keeps_speaker_for_voice_selection() -> None:
    """说话人要留住，旁白和角色才能用不同配音音色。"""
    from app.services.compose import extract_spoken

    description = "【镜头1】孙悟空说：「俺老孙来也！」【镜头2】旁白：天兵压境，云海翻涌。"
    lines = extract_spoken(description)
    assert [(line.text, line.speaker) for line in lines] == [
        ("俺老孙来也！", "孙悟空"),
        ("天兵压境，云海翻涌。", "旁白"),
    ]
    assert extract_dialogue(description) == ["俺老孙来也！", "天兵压境，云海翻涌。"]


def test_build_cues_uses_measured_voice_durations() -> None:
    """配音实测时长必须决定字幕窗口，否则音画会对不上。"""
    voices = [Path("a.mp3"), Path("b.mp3")]
    cues = build_cues(
        [Segment(1, 1, Path("a.mp4"), 6.0, ["第一句台词。", "第二句台词。"])],
        voice_durations=[3.0, 1.5],
        voice_files=voices,
    )
    assert [cue.voice for cue in cues] == voices
    assert cues[0].start == pytest.approx(0.0)
    assert cues[0].end - cues[0].start == pytest.approx(3.0)
    assert cues[1].start - cues[0].end == pytest.approx(0.25)
    assert cues[1].end - cues[1].start == pytest.approx(1.5)


def test_filter_graph_delays_voice_to_cue_start() -> None:
    """配音按字幕起点延迟混入，环境音压低，输出标签指向混合音轨。"""
    cue = SubtitleCue(
        start=1.0,
        end=3.0,
        text="俺老孙来也！",
        voice=Path("voice.mp3"),
        voice_duration=2.0,
    )
    graph, audio_label = compose_mod._filter_graph(
        [Segment(1, 1, Path("a.mp4"), 4.0, [cue.text], has_audio=True)],
        [cue],
        1280,
        720,
        24,
    )
    assert "adelay=1000|1000" in graph
    assert "amix=inputs=2:duration=first:normalize=0" in graph
    assert audio_label == "[mixed]"


def test_build_cues_clamps_long_dialogue_into_segment() -> None:
    """台词字数远超段落时长时等比压缩，仍落在段内。"""
    long_line = "这是一句非常长的台词" * 6
    cues = build_cues([Segment(1, 1, Path("a.mp4"), 3.0, [long_line])])
    assert len(cues) == 1
    assert cues[0].end <= 3.0 + 1e-6
    assert cues[0].end > cues[0].start


@pytest.mark.parametrize("font", ["Microsoft YaHei", "Noto Sans CJK SC"])
def test_build_ass_has_style_and_dialogues(monkeypatch: pytest.MonkeyPatch, font: str) -> None:
    """ASS 要有合法头部、中文字体与逐条 Dialogue。"""
    monkeypatch.setattr(compose_mod.settings, "SUBTITLE_FONT", font)
    cues = build_cues([Segment(1, 1, Path("a.mp4"), 4.0, ["你好世界。"])])
    ass = build_ass(cues, 1280, 720)

    assert "[Script Info]" in ass
    assert "PlayResX: 1280" in ass
    assert f"Style: Default,{font}," in ass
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
        assert result.relative.startswith(f"generated/compose/{eid}-r0-")
        assert not result.preview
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
        assert result.preview
        episode = await session.get(Episode, eid)
        assert episode is not None and episode.video_url is None
        assert episode.status == "draft"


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


def test_short_lines_fit_within_clip() -> None:
    """一段内多条短台词仍应在片段内显示。"""
    cues = build_cues([Segment(1, 1, Path("a.mp4"), 2.0, ["啊", "嗯", "唉", "好"])])
    assert all(0 <= cue.start < cue.end <= 2.0 for cue in cues)


@requires_ffmpeg
async def test_portrait_and_audio_across_silent_clip(
    session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """竖屏导出保留有声镜头且静音片段不移动原声时间轴。"""
    monkeypatch.setattr(compose_mod, "storage_root", lambda: tmp_path)
    _make_clip(tmp_path / "silent.mp4", "red", 1)
    tone = run_ffmpeg(
        [
            "-i",
            str(tmp_path / "silent.mp4"),
            "-f",
            "lavfi",
            "-i",
            "sine=d=1",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            str(tmp_path / "tone.mp4"),
        ]
    )
    assert tone.ok
    assert (await probe_media(tmp_path / "tone.mp4")).has_audio
    assert not (await probe_media(tmp_path / "silent.mp4")).has_audio
    did, eid = await _seed_episode(
        session_factory, tmp_path, [("/static/silent.mp4", 1), ("/static/tone.mp4", 1)]
    )
    async with session_factory() as session:
        drama = await session.get(Drama, did)
        assert drama
        drama.aspect_ratio = "9:16"
        await session.commit()
        result = await compose_episode(session, eid)
        assert (result.width, result.height) == (720, 1280)
        assert result.duration == pytest.approx(2.0, abs=0.15)
        sound = run_ffmpeg(
            [
                "-i",
                str(tmp_path / result.relative),
                "-vn",
                "-af",
                "silencedetect=n=-40dB:d=0.3",
                "-f",
                "null",
                "-",
            ]
        )
        assert sound.ok and "silence_end:" in sound.stderr
        end = float(sound.stderr.split("silence_end:")[1].split()[0])
        assert end == pytest.approx(1, abs=0.05)


@requires_ffmpeg
async def test_mock_preview_does_not_replace_formal_cut(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """同集多次导出保留历史，刷新后既能查看预览也能找到原成片。"""
    monkeypatch.setattr(compose_mod, "storage_root", lambda: tmp_path)
    _make_clip(tmp_path / "clip.mp4", "blue", 1)
    did, eid = await _seed_episode(session_factory, tmp_path, [("/static/clip.mp4", 1)])
    url = f"/api/v1/compose/episodes/{eid}"
    first = await client.post(url, json={"attempt": 0})
    assert first.status_code == 200
    formal = first.json()["data"]
    assert not formal["preview"]
    original = (tmp_path / formal["relative"]).read_bytes()
    async with session_factory() as session:
        session.add(
            Asset(
                drama_id=did,
                url="/static/clip.mp4",
                details={"provider": "mock", "placeholder": False},
            )
        )
        await session.commit()
    submitted = await client.post(f"{url}/jobs")
    assert submitted.status_code == 202
    state = (await client.get(f"{url}/jobs/latest")).json()["data"]
    assert state["status"] == "completed"
    assert state["result"]["preview"]
    assert state["result"]["mock_storyboards"] == [1]
    assert state["result"]["url"] != formal["url"]
    assert state["published_url"] == formal["url"]
    assert [v["url"] for v in state["history"]] == [state["result"]["url"], formal["url"]]
    assert (tmp_path / formal["relative"]).read_bytes() == original
    # 输入失效后再合成不能覆盖旧结果。
    (tmp_path / "clip.mp4").write_bytes(b"broken")
    await client.post(f"{url}/jobs")
    failure = (await client.get(f"{url}/jobs/latest")).json()["data"]
    assert failure["status"] == "failed" and failure["error_msg"]
    assert failure["result"]["url"] == state["result"]["url"]
    assert failure["published_url"] == formal["url"]


async def test_repeated_requests_and_interruption(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """同集并发点击仅返回一个任务号，异常退出后该任务可重新发起。"""
    monkeypatch.setattr(compose_mod, "AsyncSessionLocal", session_factory)
    _, eid = await _seed_episode(session_factory, tmp_path, [])
    async with session_factory() as session:
        ep = await session.get(Episode, eid)
        assert ep is not None
        job, created = await compose_mod.reserve_composition(session, ep)
        assert created
    url = f"/api/v1/compose/episodes/{eid}"
    assert (await client.post(f"{url}/jobs")).json()["data"]["id"] == job.id
    assert (await client.post(url)).status_code == 409
    await compose_mod.recover_interrupted_compositions()
    async with session_factory() as session:
        jobs = list(await session.scalars(select(VideoMerge)))
        assert len(jobs) == 1
        assert jobs[0].status == "failed" and jobs[0].completed_at


@requires_ffmpeg
async def test_storyboard_changed_during_render_skips_publication(
    session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """编码期间发生分镜替换时，丢弃本次输出，避免回填旧片。"""
    monkeypatch.setattr(compose_mod, "storage_root", lambda: tmp_path)
    _make_clip(tmp_path / "clip.mp4", "red", 1)
    _, eid = await _seed_episode(session_factory, tmp_path, [("/static/clip.mp4", 1)])
    real_render = compose_mod._render

    async def replace_during_render(
        target: Path,
        segments: list[Segment],
        cues: list[compose_mod.SubtitleCue],
        width: int,
        height: int,
    ) -> compose_mod.MediaInfo:
        info = await real_render(target, segments, cues, width, height)
        async with session_factory() as editor:
            board = await editor.scalar(select(Storyboard).where(Storyboard.episode_id == eid))
            assert board
            board.description = "旁白：新增台词。"
            await editor.commit()
        return info

    monkeypatch.setattr(compose_mod, "_render", replace_during_render)
    async with session_factory() as session:
        with pytest.raises(compose_mod.ComposeError, match="合成期间"):
            await compose_episode(session, eid)
        assert await session.scalar(select(Asset)) is None
        assert not list((tmp_path / "generated" / "compose").iterdir())


def test_cues_use_timed_subshots_and_clean_speakers() -> None:
    description = "【镜头1】雨停。【镜头2】她回头。小雨说：“走吧。”旁白：天亮了。小张说：「好。」"
    lines = compose_mod.extract_spoken(description, "0-2秒：窗外\n2-10秒：回头")
    assert [(line.speaker, line.text) for line in lines] == [
        ("小雨", "走吧。"),
        ("旁白", "天亮了。"),
        ("小张", "好。"),
    ]
    assert lines[0].position == 0.2
    assert compose_mod.extract_spoken(description, "0-2秒：窗外\n3-5秒：回头")[0].position == 0.5
    segment = Segment(1, 1, Path("a"), 5, ["走吧。"], positions=(lines[0].position,))
    assert build_cues([segment])[0].start == pytest.approx(1.0)
    assert compose_mod._ass_time(59.999) == "0:01:00.00"


def test_excess_voice_speed_rejected_before_encoding() -> None:
    segment = Segment(1, 1, Path("a"), 2, ["太长"])
    cues = build_cues([segment], voice_files=[Path("a.mp3")], voice_durations=[4.0])
    with pytest.raises(compose_mod.ComposeError, match="配音过长"):
        compose_mod._filter_graph([segment], cues, 640, 360, 24)


@requires_ffmpeg
async def test_consecutive_dissolves_and_audio_timing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(compose_mod, "storage_root", lambda: tmp_path)
    shots = []
    for i, color in enumerate(["red", "blue", "green", "yellow"], start=1):
        _make_clip(tmp_path / f"{i}.mp4", color, 2)
        text = "【叠化】" if i < 4 else ""
        shots.append(compose_mod._Shot(i, i, f"/static/{i}.mp4", text, "v1"))
    segments, missing = await compose_mod._collect_segments(shots, set())
    assert not missing
    assert [seg.overlap for seg in segments] == [0, 0.25, 0.25, 0]
    segments[-1].lines.append("好")
    tone = tmp_path / "tone.wav"
    assert run_ffmpeg(["-f", "lavfi", "-i", "sine=d=1", str(tone)]).ok
    cues = build_cues(segments, voice_files=[tone], voice_durations=[1.0])
    assert cues[0].start == pytest.approx(5.5)
    output = tmp_path / "merged.mp4"
    info = await compose_mod._render(output, segments, cues, 640, 360)
    assert info.duration == pytest.approx(7.5, abs=0.05)
    sound = run_ffmpeg(
        ["-i", str(output), "-vn", "-af", "silencedetect=n=-40dB:d=0.3", "-f", "null", "-"]
    )
    assert sound.ok
    assert float(sound.stderr.split("silence_end:")[1].split()[0]) == pytest.approx(5.5, abs=0.03)


@requires_ffmpeg
async def test_failed_voiceover_preserves_previous_cut(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services import voiceover

    async def offline(*args: object) -> None:
        raise RuntimeError("offline")

    monkeypatch.setattr(voiceover, "synthesize_line", offline)
    monkeypatch.setattr(compose_mod, "storage_root", lambda: tmp_path)
    _make_clip(tmp_path / "clip.mp4", "blue", 2)
    _, eid = await _seed_episode(session_factory, tmp_path, [("/static/clip.mp4", 5)])
    url = f"/api/v1/compose/episodes/{eid}/jobs"
    await client.post(url)
    result = (await client.get(url + "/latest")).json()["data"]["result"]
    assert result["silent_shots"] == result["short_shots"] == [1]
    await client.post(url + "?voiceover=true")
    state = (await client.get(url + "/latest")).json()["data"]
    assert state["status"] == "failed" and "配音失败" in state["error_msg"]
    assert state["published_url"] == result["url"]
    assert len(state["history"]) == 1


@requires_ffmpeg
async def test_edit_plan_preview_preserves_master_and_renders_insert(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(compose_mod, "storage_root", lambda: tmp_path)
    _make_clip(tmp_path / "base.mp4", "red", 3)
    _make_clip(tmp_path / "insert.mp4", "blue", 2)
    did, eid = await _seed_episode(session_factory, tmp_path, [("/static/base.mp4", 3)])
    async with session_factory() as session:
        board = await session.scalar(select(Storyboard).where(Storyboard.episode_id == eid))
        episode = await session.get(Episode, eid)
        assert board and episode
        episode.video_url = "/static/previous.mp4"
        board.description = "【镜头1】小明说：「好。」"
        take = Asset(drama_id=did, storyboard_id=board.id, type="video", url="/static/insert.mp4")
        session.add(take)
        await session.commit()
        sid = str(board.id)
    base = f"/api/v1/compose/episodes/{eid}"
    options = (await client.get(base + "/edit-options")).json()["data"]
    assert options["speakers"] == ["小明"]
    assert [t["id"] for t in options["takes"]] == [take.id]
    plan = {
        "shots": {
            sid: {
                "speed": 0.75,
                "caption": "次日清晨",
                "speech_start": 2,
                "insert_asset_id": take.id,
                "insert_seconds": 1.5,
                "insert_zoom": 1.5,
            }
        },
        "fade_end": True,
    }
    assert (await client.post(base + "/jobs", json=plan)).status_code == 202
    state = (await client.get(base + "/jobs/latest")).json()["data"]
    result = state["result"]
    assert state["published_url"] == "/static/previous.mp4"
    assert result["preview"] and result["edit_plan"]["shots"][sid]["insert_zoom"] == 1.5
    assert result["duration"] == pytest.approx(4.0, abs=0.05) and result["cues"] == 2
    # 直接解码前后各一帧，验证插镜确实出现且没有提前覆盖主镜头。
    for t, channel in [(1, 0), (3, 2)]:
        pixel = tmp_path / f"{t}.rgb"
        probe = run_ffmpeg(
            [
                "-ss",
                str(t),
                "-i",
                str(tmp_path / result["relative"]),
                "-frames:v",
                "1",
                "-vf",
                "scale=1:1",
                "-pix_fmt",
                "rgb24",
                "-f",
                "rawvideo",
                str(pixel),
            ]
        )
        assert probe.ok and pixel.read_bytes()[channel] > 180
    cut = {"shots": {sid: {"trim_start": 0.5, "trim_end": 0.75}}}
    assert (await client.post(base + "/jobs", json=cut)).status_code == 202
    shorter = (await client.get(base + "/jobs/latest")).json()["data"]["result"]
    assert not shorter["short_shots"] and shorter["duration"] == pytest.approx(1.75, abs=0.05)
    # 重新载入版本参数，只有明确关闭预览才能发布。
    saved = result["edit_plan"]
    saved["preview_only"] = False
    await client.post(base + "/jobs", json=saved)
    state = (await client.get(base + "/jobs/latest")).json()["data"]
    assert not state["result"]["preview"]
    assert state["published_url"] == state["result"]["url"]


@requires_ffmpeg
async def test_reject_cross_shot_inserts_and_invalid_edits(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(compose_mod, "storage_root", lambda: tmp_path)
    _make_clip(tmp_path / "clip.mp4", "blue", 2)
    did, eid = await _seed_episode(session_factory, tmp_path, [("/static/clip.mp4", 2)])
    async with session_factory() as session:
        sid = await session.scalar(select(Storyboard.id).where(Storyboard.episode_id == eid))
        assert sid
        asset = Asset(drama_id=did, storyboard_id=sid + 1, type="video", url="/static/clip.mp4")
        session.add(asset)
        await session.commit()
    base = f"/api/v1/compose/episodes/{eid}"
    for edit in ({"speed": 0}, {"insert_zoom": 99}, {"transition": "bad"}):
        response = await client.post(base + "/jobs", json={"shots": {str(sid): edit}})
        assert response.status_code == 422
    for edit in (
        {"insert_asset_id": asset.id},
        {"transition": "dissolve"},
        {"speech_start": 5},
    ):
        response = await client.post(base, json={"edit_plan": {"shots": {str(sid): edit}}})
        assert response.status_code == 422
    assert (await client.get(base + "/jobs/latest")).json()["data"]["history"] == []


def test_bridge_text_must_fit_in_dialogue_gap() -> None:
    seg = Segment(1, 1, Path("a"), 3, ["好。"], caption="第二日")
    with pytest.raises(compose_mod.ComposeError, match="字幕时间不足"):
        compose_mod._add_captions([seg], build_cues([seg]))


@requires_ffmpeg
async def test_complete_clips_missing_last_scene_still_preview(
    session_factory: async_sessionmaker[AsyncSession], tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(compose_mod, "storage_root", lambda: tmp_path)
    _make_clip(tmp_path / "generated/video/a.mp4", "0x203040", 2)
    _, eid = await _seed_episode(session_factory, tmp_path, [("/static/generated/video/a.mp4", 2)])
    async with session_factory() as session:
        ep = await session.get(Episode, eid)
        shot = await session.scalar(select(Storyboard).where(Storyboard.episode_id == eid))
        assert ep and shot
        ep.script_content = "## S01 | 用餐区\n上菜\n## S02 | 用餐区\n点评"
        ep.video_url = "/static/original.mp4"
        shot.script_scene = 1
        await session.commit()
        result = await compose_episode(session, eid)
        assert not result.missing and result.preview
        assert result.blockers == ("剧本缺场 S02",)
        assert ep.video_url == "/static/original.mp4"


@pytest.mark.asyncio
async def test_trim_before_speed_and_reject_empty_cut() -> None:
    from unittest.mock import AsyncMock

    from app.schemas.edit_plan import EditPlan, ShotEdit

    source = Segment(1, 1, Path("shot.mp4"), 5, [], has_audio=True)
    plan = EditPlan(shots={1: ShotEdit(trim_start=1, trim_end=1, speed=1.5)})
    edited = await compose_mod._apply_edits(AsyncMock(), [source], plan, 1, 1)
    assert edited[0].duration == 2 and source.duration == 5
    graph, _ = compose_mod._filter_graph(edited, [], 640, 360, 24)
    assert "trim=start=1.000000,setpts" in graph and "atrim=start=1.000000,asetpts" in graph
    plan.shots[1].trim_end = 4
    with pytest.raises(compose_mod.ComposeError, match="0.5"):
        await compose_mod._apply_edits(AsyncMock(), [source], plan, 1, 1)


@requires_ffmpeg
async def test_capture_frame_rejects_stale_and_reuses_image(
    session_factory: async_sessionmaker[AsyncSession], client: AsyncClient, tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.api.v1 import assets

    monkeypatch.setattr(compose_mod, "storage_root", lambda: tmp_path)
    monkeypatch.setattr(assets, "storage_root", lambda: tmp_path)
    _make_clip(tmp_path / "a.mp4", "red", 2)
    did, eid = await _seed_episode(session_factory, tmp_path, [("/static/a.mp4", 2)])
    async with session_factory() as session:
        sid = await session.scalar(select(Storyboard.id).where(Storyboard.episode_id == eid))
    body = {"storyboard_id": sid, "video_url": "/static/b.mp4", "seconds": 1}
    url = "/api/v1/assets/frames"
    assert (await client.post(url, json=body)).status_code == 409
    body["video_url"] = "/static/a.mp4"
    res = await client.post(url, json=body)
    assert res.status_code == 201, res.text
    img = res.json()["data"]
    assert local_file_for_url(img["url"])
    options = await client.get("/api/v1/assets/images", params={"drama_id": did})
    assert img in options.json()["data"]
    body["seconds"] = 12
    assert (await client.post(url, json=body)).status_code == 422
