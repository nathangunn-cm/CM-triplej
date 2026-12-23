/* Community Music airplay core: dayparts, rotation status and alerts.
   Shared by the dashboard (index.html) and the report (report.html), so both always agree.
   All thresholds live in the settings blocks below. */
window.CMAirplay = (() => {
  // ===================================================================== SETTINGS
  // Dayparts are clock-based, named after triple j's weekday shows. Edit if the schedule changes.
  // days: "wk" = Mon–Fri, "we" = Sat–Sun, "all" = every day. Hours are 24h; 17.5 = 5:30pm.
  const DAYPARTS = [
    { id: "breakfast", label: "Breakfast",        hours: "Weekdays 6–9am",       tier: "prime", days: "wk",  from: 6,    to: 9 },
    { id: "mornings",  label: "Mornings",         hours: "Weekdays 9am–12pm",    tier: "prime", days: "wk",  from: 9,    to: 12 },
    { id: "lunch",     label: "Lunch",            hours: "Weekdays 12–3pm",      tier: "prime", days: "wk",  from: 12,   to: 15 },
    { id: "drive",     label: "Drive",            hours: "Weekdays 3–5:30pm",    tier: "prime", days: "wk",  from: 15,   to: 17.5 },
    { id: "evenings",  label: "Weekday evenings", hours: "Weekdays 5:30pm–12am", tier: "mid",   days: "wk",  from: 17.5, to: 24 },
    { id: "wkndday",   label: "Weekend daytime",  hours: "Sat–Sun 6am–6pm",      tier: "mid",   days: "we",  from: 6,    to: 18 },
    { id: "wkndeve",   label: "Weekend evenings", hours: "Sat–Sun 6pm–12am",     tier: "mid",   days: "we",  from: 18,   to: 24 },
    { id: "overnight", label: "Overnight",        hours: "Every day 12–6am",     tier: "low",   days: "all", from: 0,    to: 6 },
  ];
  const TIERS = {
    prime: { label: "Weekday prime time", short: "Prime time", sub: "Breakfast, Mornings, Lunch, Drive", color: "var(--purple)", hex: "#7940ff" },
    mid:   { label: "Evenings & weekends", short: "Evenings & weekends", sub: "Weekday evenings, weekend shows", color: "var(--mid)", hex: "#b49bff" },
    low:   { label: "Overnight", short: "Overnight", sub: "12–6am, every day", color: "var(--low)", hex: "#c4c4cf" },
  };

  // Rotation is judged on one station, over rolling 7-day weeks ending at the latest data.
  const ROTATION = {
    station: "triplej",
    // level = average spins a week over the last 2 weeks
    levels: [ { min: 14, id: "high" }, { min: 7, id: "medium" }, { min: 3, id: "light" }, { min: 0.5, id: "occasional" } ],
    newDays: 14,             // added to rotation (or first spin) within this many days = "New add" / "First play"
    offAirDays: 14,          // no spin for this many days = "Off air"
    building:  { ratio: 1.4, minGain: 3, minSpins: 4 },        // last 7 days vs average of the 2 weeks before
    stepping:  { ratio: 0.65, minDrop: 3, minPrior: 4 },       // last 7 days vs average of the 3 weeks before
    offPeak:   { ratio: 0.7, minPeak: 8, lookbackWeeks: 10 },  // 2-week average vs best 2-week average
    shareDrop: { points: 15, minSpins: 6, minPrev: 8 },        // prime-time share, last 14 days vs the 28 days before
    lostDaytime: { minPrevPrime: 4, minSpins: 3 },             // ≥3 spins this week but none in prime time, after ≥4 prime spins in the 4 weeks before
    quiet:     { minPrior: 2, maxDays: 21 },                   // went silent after ≥2 a week; alert for up to 21 days
    backGapDays: 21,                                           // returned after at least this long off air
  };
  const STATUS = {
    new:        { label: "New add",         tone: "good",  desc: "First spins on the station in the last two weeks." },
    building:   { label: "Building",        tone: "good",  desc: "Clearly more spins this week than the two weeks before." },
    high:       { label: "High rotation",   tone: "high",  desc: "About 14 or more spins a week over the last two weeks." },
    medium:     { label: "Medium rotation", tone: "medium",desc: "About 7–13 spins a week over the last two weeks." },
    light:      { label: "Light rotation",  tone: "light", desc: "About 3–6 spins a week over the last two weeks." },
    occasional: { label: "Occasional",      tone: "muted", desc: "One or two spins a week." },
    stepping:   { label: "Stepping down",   tone: "bad",   desc: "Clearly fewer spins this week than the three weeks before." },
    overnight:  { label: "Overnight only",  tone: "bad",   desc: "Spins this week, but none in weekday prime time and mostly overnight." },
    off:        { label: "Off air",         tone: "muted", desc: "No spins on the station in the last two weeks." },
    none:       { label: "Not played",      tone: "muted", desc: "No spins on the station since tracking began." },
    // tracks with no rotation add date in the roster
    firstplay:  { label: "First Play",      tone: "good",  desc: "Premiered as an official triple j First Play in the last two weeks (marked in the roster's first_play column)." },
    first:      { label: "New on air",      tone: "good",  desc: "Not on rotation; first spins on the station in the last two weeks. Not an official First Play." },
    spot:       { label: "Spot plays",      tone: "light", desc: "Not on rotation (no add date in roster.csv), but played in the last two weeks." },
    dormant:    { label: "No recent plays", tone: "muted", desc: "Not on rotation, and no spins in the last two weeks." },
  };
  // =================================================================== END SETTINGS

  const DAY = 864e5;
  const WD = { Mon: 0, Tue: 1, Wed: 2, Thu: 3, Fri: 4, Sat: 5, Sun: 6 };
  const key = p => p.artist + " || " + p.track;

  function helpers(tz) {
    const partsFmt = new Intl.DateTimeFormat("en-AU", { timeZone: tz, weekday: "short", year: "numeric", month: "numeric", day: "numeric", hour: "numeric", minute: "numeric", hourCycle: "h23" });
    const local = d => {
      const o = {}; partsFmt.formatToParts(d).forEach(x => o[x.type] = x.value);
      return { wd: WD[o.weekday], h: +o.hour % 24, m: +o.minute, y: +o.year, mo: +o.month, d: +o.day };
    };
    const daypart = d => {
      const l = local(d), hr = l.h + l.m / 60, we = l.wd >= 5;
      return DAYPARTS.find(p => (p.days === "all" || (p.days === "we") === we) && hr >= p.from && hr < p.to) || DAYPARTS[DAYPARTS.length - 1];
    };
    const fmt = (d, opts) => new Intl.DateTimeFormat("en-AU", { timeZone: tz, ...opts }).format(d);
    const fDay = d => fmt(d, { weekday: "short", day: "numeric", month: "short" });
    const fTime = d => fmt(d, { hour: "numeric", minute: "2-digit" }).replace(" ", "").toLowerCase();
    return { local, daypart, fmt, fDay, fTime };
  }

  // Adds p.t (Date) and p.dp (daypart) to every play.
  function annotate(data) {
    const h = helpers(data.timezone || "Australia/Melbourne");
    data.plays.forEach(p => { if (!p.t) p.t = new Date(p.played_time); if (!p.dp) p.dp = h.daypart(p.t); });
    return h;
  }

  // Returns Map(trackKey -> { status, label, tone, desc, alerts[], m: metrics }) for every track in roster or plays.
  function rotation(data, opts = {}) {
    const R = { ...ROTATION, ...opts };
    const h = annotate(data);
    const now = new Date(data.generated_at);
    const since = data.tracking_since ? new Date(data.tracking_since) : (data.plays[0] ? data.plays[0].t : now);
    const stationLabel = (data.station_labels || {})[R.station] || R.station;
    const tracks = new Map();
    (data.roster || []).forEach(r => tracks.set(key(r), { artist: r.artist, track: r.track, rotationAdd: r.rotation_add || "", firstPlay: r.first_play || "" }));
    // With a rotation_add column in roster.csv, only tracks with a date are treated as rotation adds.
    const hasAddColumn = (data.roster || []).some(r => Object.prototype.hasOwnProperty.call(r, "rotation_add"));
    const tzName = data.timezone || "Australia/Melbourne";
    const offset = t => { const l = h.local(new Date(t)); return Date.UTC(l.y, l.mo - 1, l.d, l.h, l.m) - Math.floor(t / 6e4) * 6e4; };
    const localMidnight = ymd => { const [y, mo, d] = ymd.split("-").map(Number); const g = Date.UTC(y, mo - 1, d); let t = g - offset(g); return new Date(g - offset(t)); };
    void tzName;
    data.plays.forEach(p => { if (!tracks.has(key(p))) tracks.set(key(p), { artist: p.artist, track: p.track }); });
    const byKey = new Map();
    data.plays.forEach(p => { const k = key(p); if (!byKey.has(k)) byKey.set(k, []); byKey.get(k).push(p); });

    const ago = n => new Date(now - n * DAY);
    const inWin = (p, a, b) => p.t > ago(a) && p.t <= ago(b);         // between a and b days ago
    const plural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;
    const when = d => `${h.fDay(d)}, ${h.fTime(d)}`;
    const r1 = x => Math.round(x * 10) / 10;
    const pct = (n, d) => d ? Math.round((n / d) * 100) : 0;

    const out = new Map();
    tracks.forEach((t, k) => {
      const all = (byKey.get(k) || []).slice().sort((a, b) => a.t - b.t);
      const st = all.filter(p => p.station === R.station && p.t <= now);
      const m = {};
      m.weeks = Array.from({ length: R.offPeak.lookbackWeeks + 1 }, (_, i) => st.filter(p => inWin(p, 7 * (i + 1), 7 * i)).length);
      m.primeWeeks = Array.from({ length: 5 }, (_, i) => st.filter(p => inWin(p, 7 * (i + 1), 7 * i) && p.dp.tier === "prime").length);
      m.w0 = m.weeks[0];
      m.avg2 = (m.weeks[0] + m.weeks[1]) / 2;
      m.first = st[0] ? st[0].t : null;
      m.last = st.length ? st[st.length - 1].t : null;
      const primes = st.filter(p => p.dp.tier === "prime");
      m.lastPrime = primes.length ? primes[primes.length - 1].t : null;
      m.firstPrime = primes[0] ? primes[0].t : null;
      // prior weeks only count once the track was on air and tracking had begun
      const priorWeeks = [1, 2, 3].filter(i => m.first && m.first <= ago(7 * i) && since <= ago(7 * (i + 1)));
      m.priorAvg = priorWeeks.length ? priorWeeks.reduce((a, i) => a + m.weeks[i], 0) / priorWeeks.length : null;
      const recent2 = priorWeeks.filter(i => i <= 2);
      m.prior2Avg = recent2.length ? recent2.reduce((a, i) => a + m.weeks[i], 0) / recent2.length : null;
      const w14 = st.filter(p => inWin(p, 14, 0)), w28 = st.filter(p => inWin(p, 42, 14));
      m.spins14 = w14.length; m.prime14 = w14.filter(p => p.dp.tier === "prime").length;
      m.spinsPrev28 = w28.length; m.primePrev28 = w28.filter(p => p.dp.tier === "prime").length;
      m.share14 = pct(m.prime14, m.spins14); m.sharePrev28 = pct(m.primePrev28, m.spinsPrev28);
      const wk0 = st.filter(p => inWin(p, 7, 0));
      m.prime7 = wk0.filter(p => p.dp.tier === "prime").length;
      m.low7 = wk0.filter(p => p.dp.tier === "low").length;
      let peak = 0, peakAt = null;
      for (let i = 1; i < m.weeks.length - 1; i++) {
        if (!m.first || m.first > ago(7 * (i + 1)) || since > ago(7 * (i + 2))) continue;
        const v = (m.weeks[i] + m.weeks[i + 1]) / 2;
        if (v > peak) { peak = v; peakAt = ago(7 * (i + 2)); }
      }
      m.peak2 = peak; m.peakFrom = peakAt;
      // earlier Unearthed history, for crossovers
      m.unearthedBefore = m.first ? all.filter(p => p.station === "unearthed" && p.t < m.first).length : 0;
      // gap before the latest return to air
      let gap = 0;
      for (let i = 1; i < st.length; i++) if (st[i].t > ago(7)) { gap = Math.max(gap, (st[i].t - st[i - 1].t) / DAY); }
      m.returnGap = gap;

      // ----- rotation add (from roster.csv)
      m.addDate = /^\d{4}-\d{2}-\d{2}$/.test(t.rotationAdd || "") ? localMidnight(t.rotationAdd) : null;
      const onRotation = !hasAddColumn || (m.addDate && m.addDate <= now);
      m.onRotation = !!onRotation; m.mode = onRotation ? "rotation" : "spot";
      if (m.addDate) { const since = st.filter(p => p.t >= m.addDate); m.sinceAdd = since.length; m.primeSinceAdd = since.filter(p => p.dp.tier === "prime").length; }
      m.artistFirst = m.first ? !data.plays.some(p => p.artist === t.artist && p.station === R.station && p.t < m.first) : false;
      // ----- official First Play (only when marked in the roster; a first spin is not a First Play)
      m.firstPlay = !!t.firstPlay;
      m.firstPlayDate = /^\d{4}-\d{2}-\d{2}$/.test(t.firstPlay || "") ? localMidnight(t.firstPlay) : (t.firstPlay ? m.first : null);
      m.firstPlayRecent = !!(m.firstPlayDate && m.firstPlayDate > ago(R.newDays) && m.firstPlayDate <= now);

      // ----- status
      let status;
      if (onRotation) {
        const isNew = hasAddColumn ? m.addDate > ago(R.newDays) : (m.first && m.first > ago(R.newDays));
        if (isNew) status = "new";
        else if (!st.length) status = "none";
        else if (m.last < ago(R.offAirDays)) status = "off";
        else if (m.w0 >= 3 && !m.prime7 && m.low7 / m.w0 >= 0.5) status = "overnight";
        else if (m.priorAvg != null && m.priorAvg >= R.stepping.minPrior && m.w0 <= R.stepping.ratio * m.priorAvg && m.priorAvg - m.w0 >= R.stepping.minDrop) status = "stepping";
        else if (m.prior2Avg != null && m.w0 >= R.building.minSpins && m.w0 >= m.weeks[1] && m.w0 >= R.building.ratio * m.prior2Avg && m.w0 - m.prior2Avg >= R.building.minGain) status = "building";
        else status = (R.levels.find(l => m.avg2 >= l.min) || { id: "occasional" }).id;
      } else {
        if (m.firstPlayRecent) status = "firstplay";
        else if (!st.length) status = "none";
        else if (m.first > ago(R.newDays)) status = "first";
        else if (m.last < ago(R.offAirDays)) status = "dormant";
        else status = "spot";
      }

      // ----- alerts
      const alerts = [];
      const add = (id, tone, title, detail) => alerts.push({ id, tone, title, detail });
      const firstLine = () => `${when(m.first)} (${st[0].dp.label})` +
        (m.unearthedBefore ? `, after ${plural(m.unearthedBefore, "Unearthed spin")}` : "") + "." +
        (m.artistFirst ? ` ${t.artist}'s first ${stationLabel} play since tracking began (${h.fmt(since, { day: "numeric", month: "short" })}).` : "");
      if (status === "new" && hasAddColumn) {
        add("new", "good", "Added to rotation",
          `Added ${h.fDay(m.addDate)}. ${plural(m.sinceAdd, "spin")} since` + (m.sinceAdd ? `, ${m.primeSinceAdd} in weekday prime time.` : ".") +
          (m.first && m.first < m.addDate ? ` First played ${h.fDay(m.first)}.` : ""));
      } else if (status === "new") {
        add("new", "good", m.unearthedBefore ? "Crossed over from Unearthed" : "New add",
          `First ${stationLabel} spin ${when(m.first)} (${st[0].dp.label})` +
          (m.unearthedBefore ? `, after ${plural(m.unearthedBefore, "Unearthed spin")}` : "") +
          `. ${plural(st.length, "spin")} so far` + (m.prime14 ? `, ${m.prime14} in weekday prime time.` : "."));
      }
      if (m.firstPlayRecent) {
        const sinceFp = st.filter(p => p.t >= m.firstPlayDate).length;
        add("first-play", "good", "First Play", `Premiered as a ${stationLabel} First Play ${h.fDay(m.firstPlayDate)}. ` +
          `${plural(sinceFp, "spin")} since` + (onRotation && m.addDate ? `; added to rotation ${h.fDay(m.addDate)}.` : "."));
      }
      if (status === "first")
        add("first-spin", "good", m.unearthedBefore ? "Crossed over from Unearthed" : m.artistFirst ? `First ${stationLabel} spin for the artist` : `First ${stationLabel} spin`,
          firstLine() + (st.length > 1 ? ` ${plural(st.length, "spin")} so far.` : ""));
      if (status === "building")
        add("building", "good", "Building", `${plural(m.w0, "spin")} in the last 7 days, up from an average of ${r1(m.prior2Avg)} a week over the 2 weeks before.`);
      if (status !== "new" && status !== "first" && status !== "firstplay" && m.firstPrime && m.firstPrime > ago(7) && m.first < ago(7))
        add("first-prime", "good", "First weekday prime-time spin", `${when(m.firstPrime)} (${primes[0].dp.label}).`);
      if (status !== "new" && status !== "first" && status !== "firstplay" && m.returnGap >= R.backGapDays)
        add("back", "good", onRotation ? "Back on air" : "Played again", `Returned after ${Math.round(m.returnGap)} days without a ${stationLabel} spin.`);
      if (onRotation) {
        if (status === "stepping")
          add("stepping", "bad", "Spins dropping", `${plural(m.w0, "spin")} in the last 7 days, down from an average of ${r1(m.priorAvg)} a week over the 3 weeks before.`);
        if (status === "overnight")
          add("overnight", "bad", "Overnight only this week", `${plural(m.w0, "spin")} in the last 7 days, none in weekday prime time and ${m.low7} overnight.`);
        const prevPrime4 = m.primeWeeks.slice(1, 5).reduce((a, b) => a + b, 0);
        const lostDaytime = st.length && status !== "off" && status !== "new" && !m.prime7 && m.w0 >= R.lostDaytime.minSpins && prevPrime4 >= R.lostDaytime.minPrevPrime;
        if (lostDaytime && status !== "overnight")
          add("lost-daytime", "bad", "Lost its daytime slots", `No weekday prime-time spin since ${when(m.lastPrime)}, after ${prevPrime4} in the 4 weeks before.`);
        if (!lostDaytime && status !== "overnight" && m.spins14 >= R.shareDrop.minSpins && m.spinsPrev28 >= R.shareDrop.minPrev && m.sharePrev28 - m.share14 >= R.shareDrop.points)
          add("share", "watch", "Prime-time share falling", `${m.share14}% of spins in weekday prime time over the last 14 days, down from ${m.sharePrev28}% in the 28 days before.`);
        if (status !== "stepping" && status !== "new" && m.peak2 >= R.offPeak.minPeak && m.avg2 <= R.offPeak.ratio * m.peak2)
          add("off-peak", "watch", "Down from its peak", `${r1(m.avg2)} spins a week over the last 2 weeks, against a peak of ${r1(m.peak2)} a week in the fortnight from ${h.fmt(m.peakFrom, { day: "numeric", month: "short" })}.`);
        if (m.last && m.last <= ago(7) && m.last > ago(R.quiet.maxDays)) {
          const before = [1, 2, 3, 4].map(i => st.filter(p => p.t > new Date(m.last - 7 * i * DAY) && p.t <= new Date(m.last - 7 * (i - 1) * DAY)).length);
          const avgBefore = before.reduce((a, b) => a + b, 0) / 4;
          if (avgBefore >= R.quiet.minPrior)
            add("quiet", "bad", "Gone quiet", `No ${stationLabel} spin since ${when(m.last)}, after about ${r1(avgBefore)} a week in the month before.`);
        }
      }
      const meta = STATUS[status];
      out.set(k, { ...t, key: k, status, label: meta.label, tone: meta.tone, desc: meta.desc, alerts, m });
    });
    return { now, station: R.station, stationLabel, hasAddColumn, tracks: out };
  }

  const TONE_ORDER = { bad: 0, watch: 1, good: 2 };
  const sortAlerts = list => list.slice().sort((a, b) => TONE_ORDER[a.alert.tone] - TONE_ORDER[b.alert.tone] || a.artist.localeCompare(b.artist));

  return { DAYPARTS, TIERS, ROTATION, STATUS, helpers, annotate, rotation, sortAlerts, key };
})();
