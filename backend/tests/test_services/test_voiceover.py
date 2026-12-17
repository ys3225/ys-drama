"""配音服务测试：角色音色、韵律、情感调整与缓存隔离（不依赖网络）。"""

from __future__ import annotations

import pytest

from app.config import settings
from app.services import voiceover as voiceover_mod


def test_voice_for_distinguishes_narration_and_main_cast() -> None:
    """旁白与主要角色各有音色，未配置角色回退到默认音色。"""
    assert voiceover_mod.voice_for("旁白") == settings.VOICEOVER_NARRATION_VOICE
    assert voiceover_mod.voice_for("孙悟空") == "zh-CN-YunjianNeural"
    assert voiceover_mod.voice_for("二郎神") == "zh-CN-YunyangNeural"
    assert voiceover_mod.voice_for("太上老君") == "zh-CN-YunxiNeural"
    assert voiceover_mod.voice_for("无名小妖") == settings.VOICEOVER_VOICE
    assert voiceover_mod.voice_for("") == settings.VOICEOVER_VOICE


def test_prosody_is_role_specific() -> None:
    """主角亢奋、天神沉稳、老君苍老，不能所有角色一个调。"""
    wukong = voiceover_mod.prosody_for("来得好！", "孙悟空")
    erlang = voiceover_mod.prosody_for("齐天大圣，束手就擒！", "二郎神")
    laojun = voiceover_mod.prosody_for("且看这猴头如何！", "太上老君")

    assert wukong != erlang != laojun
    assert int(wukong.pitch.rstrip("Hz")) > 0
    assert int(erlang.pitch.rstrip("Hz")) < 0
    assert int(laojun.rate.rstrip("%")) < 0
    assert int(laojun.pitch.rstrip("Hz")) < int(erlang.pitch.rstrip("Hz"))


def test_prosody_emotion_lifts_exclamation_and_question() -> None:
    """感叹句提气、疑问句上扬，并可在配置中关闭。"""
    plain = voiceover_mod.prosody_for("试试看。", "孙悟空")
    excited = voiceover_mod.prosody_for("试试看！", "孙悟空")
    question = voiceover_mod.prosody_for("也敢拿我？", "孙悟空")

    assert int(excited.rate.rstrip("%")) > int(plain.rate.rstrip("%"))
    assert int(excited.volume.rstrip("%")) > int(plain.volume.rstrip("%"))
    assert int(question.pitch.rstrip("Hz")) > int(plain.pitch.rstrip("Hz"))


def test_prosody_emotion_can_be_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "VOICEOVER_EMOTION", False)
    plain = voiceover_mod.prosody_for("试试看。", "孙悟空")
    excited = voiceover_mod.prosody_for("试试看！", "孙悟空")
    assert plain == excited


def test_prosody_handles_ellipsis() -> None:
    """省略号/破折号放慢语速，留出迟疑感。"""
    plain = voiceover_mod.prosody_for("我借走了。", "孙悟空")
    paused = voiceover_mod.prosody_for("我借走了……", "孙悟空")
    assert int(paused.rate.rstrip("%")) < int(plain.rate.rstrip("%"))


def test_episode_one_cast_has_distinct_signatures() -> None:
    """第一集出场的每个角色，音色+韵律组合必须两两不同，避免听感混淆。"""
    cast = ["孙悟空", "哪吒", "巨灵神", "二郎神", "旁白"]
    signatures = [
        (voiceover_mod.voice_for(name), voiceover_mod.prosody_for("试试看！", name))
        for name in cast
    ]
    # 即使悟空与巨灵神共用云健音色，韵律差异也必须让他们可区分。
    assert len(set(signatures)) == len(cast)


def test_cache_path_is_stable_and_scoped_to_voice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """同一句台词复用缓存，不同音色不能互相覆盖。"""
    monkeypatch.setattr(
        voiceover_mod, "storage_root", lambda: settings.resolve_path("../data/static")
    )
    neutral = voiceover_mod.Prosody("+5%", "+0Hz", "+0%")
    first = voiceover_mod._cache_path("俺老孙来也！", settings.VOICEOVER_VOICE, neutral)
    again = voiceover_mod._cache_path("俺老孙来也！", settings.VOICEOVER_VOICE, neutral)
    other = voiceover_mod._cache_path("俺老孙来也！", settings.VOICEOVER_NARRATION_VOICE, neutral)
    different = voiceover_mod._cache_path("大胆妖孽！", settings.VOICEOVER_VOICE, neutral)
    re_prosodied = voiceover_mod._cache_path(
        "俺老孙来也！", settings.VOICEOVER_VOICE,
        voiceover_mod.Prosody("+20%", "+40Hz", "+10%"),
    )

    assert first == again
    assert first != other
    assert first != different
    assert first != re_prosodied  # 韵律改变必须作废旧缓存
    assert first.suffix == ".mp3"


def test_cast_overrides_share_no_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "VOICEOVER_SPEAKERS", {"太上老君": "zh-CN-YunyangNeural"})
    voice = voiceover_mod.voice_for("太上老君")
    assert voice == "zh-CN-YunyangNeural"
    prosody = voiceover_mod.Prosody("+5%", "+0Hz", "+0%")
    assert voiceover_mod._cache_path("好", voice, prosody) != voiceover_mod._cache_path(
        "好", voiceover_mod.voice_for("孙悟空"), prosody
    )
