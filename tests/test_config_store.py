from pet.config_store import ConfigStore


def test_defaults_when_missing(tmp_path):
    cs = ConfigStore(tmp_path / "config.json", defaults={"display_scale": 0.40})
    assert cs.get("display_scale") == 0.40


def test_set_persists(tmp_path):
    p = tmp_path / "config.json"
    cs = ConfigStore(p, defaults={"display_scale": 0.40})
    cs.set("display_scale", 0.55)
    cs2 = ConfigStore(p, defaults={"display_scale": 0.40})
    assert cs2.get("display_scale") == 0.55


def test_corrupt_file_falls_back(tmp_path):
    p = tmp_path / "config.json"
    p.write_text("{oops", "utf-8")
    cs = ConfigStore(p, defaults={"a": 1})
    assert cs.get("a") == 1


def test_non_dict_json_falls_back(tmp_path):
    p = tmp_path / "config.json"
    p.write_text("5", "utf-8")
    cs = ConfigStore(p, defaults={"a": 1})
    assert cs.get("a") == 1
