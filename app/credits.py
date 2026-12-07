"""Minutes of video: plans, top-ups and use.

Every plan or top-up is a *grant* of seconds, with an expiry (a monthly plan's minutes end with the month; nothing
rolls over). Processing a video *uses* seconds, taken from the grant that expires soonest. If a video fails, its use
is removed and the minutes come back.
"""
from __future__ import annotations

from . import db

DAY = 86400
PLANS = {
    #  key        price (₹)  hours  label
    "starter": {"price": 599,  "hours": 3,  "label": "Starter"},
    "pro":     {"price": 1199, "hours": 8,  "label": "Pro"},
    "max":     {"price": 2499, "hours": 20, "label": "Max"},
}
TOPUPS = {"topup1": {"price": 149, "hours": 1, "label": "1 extra hour", "days": 90}}
FREE_MINUTES = 10          # given once, at sign-up
PLAN_DAYS = 30


class NotEnoughCredit(RuntimeError):
    pass


def grant(user_id: str, seconds: float, reason: str, ref: str = "", days: float = 0) -> int:
    expires = db.now() + days * DAY if days else 0
    con = db.connect()
    cur = con.execute("INSERT INTO ledger (user_id, seconds, reason, ref, expires, created) VALUES (?,?,?,?,?,?)",
                      (user_id, float(seconds), reason, ref, expires, db.now()))
    return cur.lastrowid


def _active(con, user_id: str) -> list:
    now = db.now()
    rows = con.execute(
        "SELECT g.id, g.seconds + COALESCE((SELECT SUM(u.seconds) FROM ledger u WHERE u.grant_id = g.id), 0) AS left_, "
        "g.expires FROM ledger g WHERE g.user_id = ? AND g.seconds > 0 AND g.grant_id = 0 "
        "AND (g.expires = 0 OR g.expires > ?)", (user_id, now)).fetchall()
    rows = [dict(r) for r in rows if r["left_"] > 0.01]
    return sorted(rows, key=lambda r: (r["expires"] == 0, r["expires"]))     # soonest to expire first


def balance(user_id: str) -> float:
    """Seconds of video this user can still process."""
    return sum(r["left_"] for r in _active(db.connect(), user_id))


def take(user_id: str, seconds: float, ref: str) -> None:
    with db.tx() as con:
        grants = _active(con, user_id)
        have = sum(g["left_"] for g in grants)
        if have + 0.5 < seconds:
            raise NotEnoughCredit(f"This video is {seconds / 60:.0f} min long and you have {have / 60:.0f} min left. "
                                  "Upgrade your plan or add an extra hour.")
        need = seconds
        for g in grants:
            part = min(need, g["left_"])
            con.execute("INSERT INTO ledger (user_id, seconds, reason, ref, grant_id, created) VALUES (?,?,?,?,?,?)",
                        (user_id, -part, "video", ref, g["id"], db.now()))
            need -= part
            if need <= 0.01:
                break


def give_back(user_id: str, ref: str) -> None:
    db.run("DELETE FROM ledger WHERE user_id = ? AND ref = ? AND grant_id != 0", user_id, ref)


def start_plan(user_id: str, plan: str, payment_ref: str) -> None:
    """A paid month of a plan: its hours, valid for 30 days. The user's plan name and end date are updated."""
    p = PLANS[plan]
    if db.one("SELECT id FROM ledger WHERE ref = ? AND grant_id = 0 AND seconds > 0", payment_ref):
        return                                            # this payment was already counted (webhooks can repeat)
    grant(user_id, p["hours"] * 3600, f"plan:{plan}", payment_ref, PLAN_DAYS)
    db.update("users", user_id, plan=plan, plan_until=db.now() + PLAN_DAYS * DAY)


def add_topup(user_id: str, item: str, payment_ref: str) -> None:
    t = TOPUPS[item]
    if db.one("SELECT id FROM ledger WHERE ref = ? AND grant_id = 0 AND seconds > 0", payment_ref):
        return
    grant(user_id, t["hours"] * 3600, f"topup:{item}", payment_ref, t["days"])
