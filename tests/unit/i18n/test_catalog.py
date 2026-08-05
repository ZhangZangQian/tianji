from tianji_ops_agent.i18n import tr


def test_translate_zh():
    assert tr("errors.operation_not_found", "zh-CN") == "操作不存在"

def test_fallback_to_en_when_zh_missing():
    # 该 key 只登记了 en
    assert tr("errors.only_en_key", "zh-CN") == "Only English"

def test_unknown_locale_falls_back_to_en():
    assert tr("errors.only_en_key", "fr-FR") == "Only English"
    assert tr("errors.operation_not_found", "fr-FR") == "Operation not found"

def test_unknown_key_returns_key():
    assert tr("nope.not_a_key", "en-US") == "nope.not_a_key"

def test_interpolation():
    assert tr("skills.unknown_version_named", "zh-CN", name="probe") == "未知的 Skill 版本：probe"
    assert tr("skills.unknown_version_named", "en-US", name="probe") == "unknown Skill version: probe"

def test_skill_error_translation():
    assert tr("skills.assignment_org_mismatch", "zh-CN") == "分配的组织与请求的组织不匹配"

def test_skill_error_with_param():
    assert tr("skills.unknown_version_named", "zh-CN", name="probe") == "未知的 Skill 版本：probe"
