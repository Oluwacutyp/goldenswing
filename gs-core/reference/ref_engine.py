"""Line-for-line reference of the Rust candle engine (src/engine.rs).
Used to prove the algorithm against an independent oracle on real data."""

TFS = [("M1",60),("M3",180),("M5",300),("M15",900),("M30",1800),("H1",3600),("H2",7200),("H4",14400),("D1",86400)]

def bucket(t, secs): return t - (t % secs)

class Engine:
    def __init__(self):
        self.closed = {n: [] for n,_ in TFS}
        self.forming = {n: None for n,_ in TFS}
        self.events = 0
    def ingest_m1(self, m1):
        last = self.closed["M1"][-1]["t"] if self.closed["M1"] else None
        if last is not None and m1["t"] <= last: return
        for name, secs in TFS:
            if name == "M1":
                self.closed["M1"].append(dict(m1)); self.events += 1; continue
            start = bucket(m1["t"], secs)
            c = self.closed[name]
            if c and start <= c[-1]["t"]: continue
            f = self.forming[name]
            if f is None:
                self.forming[name] = dict(m1, t=start)
            elif f["t"] == start:
                f["h"] = max(f["h"], m1["h"]); f["l"] = min(f["l"], m1["l"])
                f["c"] = m1["c"]; f["v"] += m1["v"]
            elif f["t"] < start:
                c.append(f); self.events += 1
                self.forming[name] = dict(m1, t=start)
            else:
                continue
            f = self.forming[name]
            if m1["t"] + 60 >= f["t"] + secs:
                c.append(f); self.events += 1; self.forming[name] = None

class TickBars:
    def __init__(self): self.cur = None
    def on_tick(self, ts, price):
        start = bucket(ts, 60)
        new = {"t": start, "o": price, "h": price, "l": price, "c": price, "v": 1.0}
        if self.cur is None: self.cur = new; return None
        b = self.cur
        if b["t"] == start:
            b["h"] = max(b["h"], price); b["l"] = min(b["l"], price); b["c"] = price; b["v"] += 1; return None
        if b["t"] < start:
            self.cur = new; return b
        return None
