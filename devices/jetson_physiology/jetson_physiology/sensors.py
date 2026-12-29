"""Raw Linux measurements. Names determine coordinates, absence stays missing."""

from pathlib import Path
from .wire import CHANNELS, RAILS, ZONES, number


def _text(path):
    try:
        return path.read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        return ""


def _value(path):
    try:
        x = float(_text(path).split()[0])
        return x if number(x) else None
    except (ValueError, IndexError):
        return None


def _entries(path, pattern):
    try:
        return list(path.glob(pattern))
    except OSError:
        return []


class Sensors:
    def __init__(self, sysfs_root="/sys", proc_root="/proc"):
        self.sys = Path(sysfs_root)
        self.proc = Path(proc_root)
        self.previous = None

    def temperatures(self):
        out = {z + "_c": None for z in ZONES}
        for zone in _entries(self.sys / "devices/virtual/thermal", "thermal_zone*"):
            kind = _text(zone / "type")
            name = kind.removesuffix("-thermal")
            if name in ZONES and kind.endswith("-thermal"):
                temp = _value(zone / "temp")
                if temp is not None:
                    out[name + "_c"] = temp / 1000
        return out

    def _cpu(self):
        row = _text(self.proc / "stat").split("\n", 1)[0].split()
        prev, self.previous = self.previous, None
        if len(row) < 5 or row[0] != "cpu":
            return None
        try:
            counts = tuple(map(int, row[1:9]))  # exclude guest, already counted
        except ValueError:
            return None
        self.previous = counts
        if not prev or len(prev) != len(counts):
            return None
        delta = [a - b for a, b in zip(counts, prev, strict=True)]
        total = sum(delta)
        if min(delta) >= 0 and total:
            return 100 * (total - sum(delta[3:5])) / total
        return None

    def _ram(self):
        try:
            fields = {
                k: int(v.split()[0])
                for line in _text(self.proc / "meminfo").splitlines()
                for k, _, v in [line.partition(":")]
                if k in ("MemTotal", "MemAvailable")
            }
            total, free = fields["MemTotal"], fields["MemAvailable"]
            if total > 0 and 0 <= free <= total:
                return 100 * (total - free) / total
        except (ValueError, KeyError, IndexError):
            pass
        return None

    def read(self):
        out = dict.fromkeys(CHANNELS)
        for dev in _entries(self.sys / "class/hwmon", "hwmon*"):
            name = _text(dev / "name")
            if name == "pwmfan":
                out["fan_pwm"] = _value(dev / "pwm1")
            if name == "ina3221":
                for path in _entries(dev, "in[0-9]*_label"):
                    label = _text(path)
                    if label in RAILS:
                        index = path.name[2:-6]
                        mv = _value(dev / f"in{index}_input")
                        ma = _value(dev / f"curr{index}_input")
                        if mv is not None and ma is not None:
                            out[label + "_mw"] = mv * ma / 1000
        out.update(self.temperatures())
        out.update(cpu_pct=self._cpu(), ram_pct=self._ram(), load1=_value(self.proc / "loadavg"))
        return out
