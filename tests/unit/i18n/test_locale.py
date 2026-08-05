from tianji_ops_agent.i18n.locale import normalize_locale


def test_missing_header_defaults_to_en():
    assert normalize_locale(None) == "en-US"

def test_zh_prefix_maps_to_zh_cn():
    assert normalize_locale("zh-CN") == "zh-CN"
    assert normalize_locale("zh-TW,zh;q=0.9") == "zh-CN"
    assert normalize_locale("ZH-hans") == "zh-CN"

def test_en_maps_to_en():
    assert normalize_locale("en-US,en;q=0.9") == "en-US"
    assert normalize_locale("en-GB,en;q=0.8,fr;q=0.6") == "en-US"

def test_first_recognized_language_wins():
    # 按声明顺序取首个可识别语种（不解析 q 值权重）
    assert normalize_locale("fr;q=0.9,zh-CN;q=0.5") == "zh-CN"
    assert normalize_locale("fr;q=0.5,zh-CN;q=0.9") == "zh-CN"
    assert normalize_locale("en-US,zh-CN") == "en-US"
    assert normalize_locale("zh-CN,en-US") == "zh-CN"

def test_garbage_header_defaults_to_en():
    assert normalize_locale("!!!") == "en-US"
