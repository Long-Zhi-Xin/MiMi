"""config.json 读写：缺失/损坏回退默认值；set 即时原子落盘。"""
import json
from pathlib import Path


class ConfigStore:
    def __init__(self, path, defaults: dict):
        self.path = Path(path)
        self.data = dict(defaults)
        try:
            self.data.update(json.loads(self.path.read_text("utf-8")))
        except (OSError, ValueError):
            pass

    def get(self, key):
        return self.data.get(key)

    def set(self, key, value):
        self.data[key] = value
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), "utf-8")
        tmp.replace(self.path)
