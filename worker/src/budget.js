// Budget: one Durable Object that keeps the spending caps and the per-visitor limits.
//
// Why a Durable Object and not KV: every request goes through this one object, one at a time, and its storage is
// strongly consistent. Two visitors pressing Analyze at the same moment can't both slip under the cap. KV is
// eventually consistent (two reads can see the same old total) and allows only about one write per second per key,
// so a KV counter can undercount exactly when traffic spikes, which is when the cap matters.
//
// Money is kept in micro-dollars (1 = $0.000001), always rounded up. Visitors are kept only as a salted hash of
// their IP address, and the per-visitor counts are wiped at the start of each UTC day. No transcript text ever
// reaches this object.

export class Budget {
  constructor(state, env) {
    this.storage = state.storage;
    this.env = env;
  }

  async fetch(request) {
    const msg = await request.json();
    if (msg.op === "reserve") return json(await this.reserve(msg));
    if (msg.op === "settle") return json(await this.settle(msg));
    if (msg.op === "stats") return json(await this.stats(msg));
    return json({ error: "unknown op" }, 400);
  }

  // Start a new day or month when the date has moved on. Day keys (spend, runs, visitor counts) are wiped; the
  // month total is kept until the month changes.
  async roll(day, month) {
    const [d, m] = await Promise.all([this.storage.get("day"), this.storage.get("month")]);
    if (d !== day) {
      const old = await this.storage.list({ prefix: "v:" });
      if (old.size) await this.storage.delete([...old.keys()]);
      await this.storage.put({ day, daySpent: 0, dayRuns: 0, dayRefused: 0 });
    }
    if (m !== month) await this.storage.put({ month, monthSpent: 0, monthRuns: 0 });
  }

  // Hold the worst-case cost of one run before any call is made, so runs in flight together can't overshoot.
  async reserve({ day, month, hour, visitor, estimate, dayCap, monthCap, perHour, perDay }) {
    await this.roll(day, month);
    const s = await this.storage.get(["daySpent", "monthSpent", "dayRefused", `v:${visitor}:d`, `v:${visitor}:h${hour}`]);
    const daySpent = s.get("daySpent") || 0, monthSpent = s.get("monthSpent") || 0;
    const vDay = s.get(`v:${visitor}:d`) || 0, vHour = s.get(`v:${visitor}:h${hour}`) || 0;
    const refuse = async (reason) => {
      await this.storage.put("dayRefused", (s.get("dayRefused") || 0) + 1);
      return { ok: false, reason };
    };
    if (monthSpent + estimate > monthCap) return refuse("monthly_limit");
    if (daySpent + estimate > dayCap) return refuse("daily_limit");
    if (vDay >= perDay) return refuse("visitor_day");
    if (vHour >= perHour) return refuse("visitor_hour");
    const runs = await this.storage.get(["dayRuns", "monthRuns"]);
    await this.storage.put({
      daySpent: daySpent + estimate,
      monthSpent: monthSpent + estimate,
      dayRuns: (runs.get("dayRuns") || 0) + 1,
      monthRuns: (runs.get("monthRuns") || 0) + 1,
      [`v:${visitor}:d`]: vDay + 1,
      [`v:${visitor}:h${hour}`]: vHour + 1,
    });
    return { ok: true };
  }

  // Swap the held estimate for what the run actually cost. Never lowers below what was really used.
  async settle({ day, month, estimate, actual }) {
    const diff = actual - estimate;
    const s = await this.storage.get(["day", "month", "daySpent", "monthSpent"]);
    const put = {};
    if (s.get("day") === day) put.daySpent = Math.max(0, (s.get("daySpent") || 0) + diff);
    if (s.get("month") === month) put.monthSpent = Math.max(0, (s.get("monthSpent") || 0) + diff);
    if (Object.keys(put).length) await this.storage.put(put);
    return { ok: true };
  }

  async stats({ day, month, dayCap, monthCap, minRun = 0 }) {
    // "cap hit" means even the smallest run would now be turned away.
    await this.roll(day, month);
    const s = await this.storage.get(["daySpent", "dayRuns", "dayRefused", "monthSpent", "monthRuns"]);
    const usd = (micro) => Math.ceil(micro || 0) / 1e6;
    return {
      day, today_spent_usd: usd(s.get("daySpent")), today_cap_usd: usd(dayCap), today_runs: s.get("dayRuns") || 0,
      today_turned_away: s.get("dayRefused") || 0, today_cap_hit: (s.get("daySpent") || 0) + minRun > dayCap,
      month, month_spent_usd: usd(s.get("monthSpent")), month_cap_usd: usd(monthCap), month_runs: s.get("monthRuns") || 0,
      month_cap_hit: (s.get("monthSpent") || 0) + minRun > monthCap,
    };
  }
}

const json = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
