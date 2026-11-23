/* Quicksilver Shell — minimal iCalendar (RFC 5545) reader.
 * Enough to subscribe to a calendar feed (Google/Outlook/Proton/Nextcloud
 * "secret iCal address") and list upcoming events. Supports DTSTART with
 * DATE / UTC / floating / TZID (treated as local), and RRULE with
 * FREQ=DAILY|WEEKLY|MONTHLY|YEARLY, INTERVAL, COUNT, UNTIL, BYDAY (weekly),
 * plus EXDATE.
 */
"use strict";

function qsIcsUnfold(text) {
  return text.replace(/\r\n/g, "\n").replace(/\n[ \t]/g, "");
}

function qsIcsParseDate(value, params) {
  const v = value.trim();
  const m = v.match(/^(\d{4})(\d{2})(\d{2})(?:T(\d{2})(\d{2})(\d{2})?(Z)?)?$/);
  if (!m) return null;
  const [, y, mo, d, h, mi, s, z] = m;
  const allDay = !h || (params && /VALUE=DATE(?!-)/.test(params));
  if (allDay) return { date: new Date(+y, +mo - 1, +d), allDay: true };
  if (z) return { date: new Date(Date.UTC(+y, +mo - 1, +d, +h, +mi, +(s || 0))), allDay: false };
  return { date: new Date(+y, +mo - 1, +d, +h, +mi, +(s || 0)), allDay: false };
}

function qsIcsUnescape(s) {
  return s.replace(/\\n/gi, " ").replace(/\\([,;\\])/g, "$1").trim();
}

function qsIcsParse(text) {
  const lines = qsIcsUnfold(text).split("\n");
  const events = [];
  let cur = null;
  for (const line of lines) {
    if (line === "BEGIN:VEVENT") { cur = { exdates: [] }; continue; }
    if (line === "END:VEVENT") { if (cur && cur.start) events.push(cur); cur = null; continue; }
    if (!cur) continue;
    const idx = line.indexOf(":");
    if (idx < 0) continue;
    const head = line.slice(0, idx), value = line.slice(idx + 1);
    const [name, ...rest] = head.split(";");
    const params = rest.join(";");
    switch (name.toUpperCase()) {
      case "SUMMARY": cur.title = qsIcsUnescape(value); break;
      case "LOCATION": cur.location = qsIcsUnescape(value); break;
      case "UID": cur.uid = value.trim(); break;
      case "STATUS": cur.status = value.trim().toUpperCase(); break;
      case "DTSTART": { const d = qsIcsParseDate(value, params); if (d) { cur.start = d.date; cur.allDay = d.allDay; } break; }
      case "RRULE": cur.rrule = Object.fromEntries(value.split(";").map(p => p.split("=")).filter(p => p.length === 2).map(([k, v]) => [k.toUpperCase(), v])); break;
      case "EXDATE": for (const part of value.split(",")) { const d = qsIcsParseDate(part, params); if (d) cur.exdates.push(d.date.getTime()); } break;
    }
  }
  return events.filter(e => e.status !== "CANCELLED");
}

const QS_DAYS = { SU: 0, MO: 1, TU: 2, WE: 3, TH: 4, FR: 5, SA: 6 };

/* Expand events into concrete occurrences in [from, to). */
function qsIcsOccurrences(events, from, to, limitPerEvent = 400) {
  const out = [];
  for (const ev of events) {
    const push = d => {
      if (d >= from && d < to && !ev.exdates.includes(d.getTime())) {
        out.push({ title: ev.title || "(untitled)", start: new Date(d), allDay: ev.allDay, location: ev.location || "" });
      }
    };
    const r = ev.rrule;
    if (!r) { push(ev.start); continue; }
    const freq = r.FREQ, interval = Math.max(1, parseInt(r.INTERVAL || "1", 10));
    const count = r.COUNT ? parseInt(r.COUNT, 10) : Infinity;
    const until = r.UNTIL ? (qsIcsParseDate(r.UNTIL)?.date ?? null) : null;
    const byday = r.BYDAY ? r.BYDAY.split(",").map(x => QS_DAYS[x.slice(-2)]).filter(x => x !== undefined) : null;
    let n = 0, i = 0;
    const base = new Date(ev.start);
    while (n < count && i < 5000 && out.length < 100000) {
      let candidates = [];
      const d = new Date(base);
      if (freq === "DAILY") d.setDate(base.getDate() + i * interval), candidates = [d];
      else if (freq === "WEEKLY") {
        d.setDate(base.getDate() + i * 7 * interval);
        if (byday && byday.length) {
          const weekStart = new Date(d); weekStart.setDate(d.getDate() - d.getDay());
          candidates = byday.map(wd => { const c = new Date(weekStart); c.setDate(weekStart.getDate() + wd); c.setHours(base.getHours(), base.getMinutes(), base.getSeconds()); return c; })
            .filter(c => c >= base).sort((a, b) => a - b);
        } else candidates = [d];
      } else if (freq === "MONTHLY") { d.setMonth(base.getMonth() + i * interval); if (d.getDate() === base.getDate()) candidates = [d]; }
      else if (freq === "YEARLY") { d.setFullYear(base.getFullYear() + i * interval); if (d.getDate() === base.getDate()) candidates = [d]; }
      else { candidates = i === 0 ? [base] : []; if (i > 0) break; }
      let stop = false;
      for (const c of candidates) {
        if (until && c > until) { stop = true; break; }
        if (n >= count) { stop = true; break; }
        n++;
        if (c >= to) { stop = true; break; }
        push(c);
      }
      if (stop || (candidates[0] && candidates[0] >= to)) break;
      i++;
      if (n > limitPerEvent && !isFinite(count) && candidates[0] && candidates[0] > to) break;
    }
  }
  return out.sort((a, b) => a.start - b.start);
}
