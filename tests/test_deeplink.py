import pytest
import mobile.deeplink as mod

CASES = [
    ("dlk_source_stack", (1,)),
    ("dlk_scene_restore", (1,)),
    ("dlk_dedup_stack", (1,)),
    ("dlk_login_return", (1,)),
    ("dlk_miniapp_map", (1,)),
    ("dlk_fallback_home", (1,)),
    ("load_deeplink", (1,)),
    ("build_deeplink", (1,)),
    ("render_deeplink", (1,)),
    ("validate_deeplink", (1,)),
    ("metrics_deeplink", (1,)),
    ("audit_deeplink", (1,)),
    ("fallback_deeplink", (1,)),
    ("determinism_deeplink", (1,)),
    ("replay_deeplink", (1,)),
]

@pytest.mark.parametrize("fn_name,args", CASES)
def test_contract(fn_name, args):
    fn = getattr(mod, fn_name)
    assert fn(*args) is not None
