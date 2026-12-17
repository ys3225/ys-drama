"""场号、素材与子镜头检查。"""

from app.models.asset import Storyboard
from app.services.continuity import check_sequence


def test_scene_coverage_is_independent_of_location() -> None:
    script = "## S01 | 内\n## S02 | 内\n## S03 | 外"
    boards = [
        Storyboard(
            storyboard_number=i,
            scene_id=1,
            script_scene=s,
            duration=5,
            description="动作",
            video_prompt=f"0-5秒 转身{i}",
        )
        for i, s in enumerate([1, 1, 2, 3], 1)
    ]
    assert not check_sequence(script, boards, generated=True).blockers
    boards[-1].video_prompt = "0-2秒 站起\n3-5秒 离开"
    assert "时间码" in check_sequence(script, boards, generated=True).blockers[0]
    boards[1].video_url = boards[0].video_url = "/static/reused.mp4"
    assert "同一视频" in check_sequence(script, boards).blockers[0]
    assert check_sequence(script, boards[:1]).blockers == ["剧本缺场 S02、S03"]


def test_numbered_script_requires_mapping_but_plain_text_works() -> None:
    shot = Storyboard(storyboard_number=1)
    assert not check_sequence("未分场的自由文本", [shot]).blockers
    assert check_sequence("## S01 | 内景", [shot]).blockers


def test_line_taken_from_wrong_scene() -> None:
    line = "老程双手稳稳托起一只白瓷盘，盘里六块牛腩。"
    script = "## S01 | 厨房\n闻汤。\n## S02 | 厨房\n" + line
    boards = [Storyboard(storyboard_number=i, script_scene=i, duration=5, video_prompt="动作",
                         description="【镜头1】" + line) for i in (1, 2)]
    assert any("来自 S02" in w for w in check_sequence(script, boards).warnings)
    assert "来自 S02" in check_sequence(script, boards, generated=True).blockers[0]


def test_only_rebase_whole_global_ranges() -> None:
    from app.services.dialogue import relative_timecodes

    assert relative_timecodes("5-10秒 端盘", 5, 5) == "0-5秒 端盘"
    assert relative_timecodes("5-7秒 端盘\n7-10秒 出门", 5, 5) == "0-2秒 端盘\n2-5秒 出门"
    for bad in ("5-7秒\n8-10秒", "5-9秒", "6-11秒", "5-9秒\n8-10秒", "0-5秒"):
        assert relative_timecodes(bad, 5, 5) == bad
