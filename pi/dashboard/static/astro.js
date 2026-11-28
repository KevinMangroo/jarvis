// Sun and moon math, no network needed.
// Sunrise/sunset: standard solar equations (same method as the SunCalc library).
// Moon phase: days since a known new moon, modulo the synodic month.
(function (root) {
  const RAD = Math.PI / 180, DAY_MS = 86400000, J1970 = 2440588, J2000 = 2451545;
  const toJulian = d => d.valueOf() / DAY_MS - 0.5 + J1970;
  const fromJulian = j => new Date((j + 0.5 - J1970) * DAY_MS);
  const toDays = d => toJulian(d) - J2000;
  const E = RAD * 23.4397, J0 = 0.0009;

  function sunTimes(date, lat, lng) {
    const lw = RAD * -lng, phi = RAD * lat;
    const d = toDays(date);
    const n = Math.round(d - J0 - lw / (2 * Math.PI));
    const ds = J0 + lw / (2 * Math.PI) + n;
    const M = RAD * (357.5291 + 0.98560028 * ds);
    const C = RAD * (1.9148 * Math.sin(M) + 0.02 * Math.sin(2 * M) + 0.0003 * Math.sin(3 * M));
    const L = M + C + RAD * 102.9372 + Math.PI;
    const dec = Math.asin(Math.sin(E) * Math.sin(L));
    const jNoon = J2000 + ds + 0.0053 * Math.sin(M) - 0.0069 * Math.sin(2 * L);
    const h0 = -0.833 * RAD;
    const w = Math.acos((Math.sin(h0) - Math.sin(phi) * Math.sin(dec)) / (Math.cos(phi) * Math.cos(dec)));
    const a = J0 + (w + lw) / (2 * Math.PI) + n;
    const jSet = J2000 + a + 0.0053 * Math.sin(M) - 0.0069 * Math.sin(2 * L);
    const jRise = jNoon - (jSet - jNoon);
    return { sunrise: fromJulian(jRise), sunset: fromJulian(jSet), noon: fromJulian(jNoon) };
  }

  const SYNODIC = 29.530588853;
  const KNOWN_NEW = Date.UTC(2000, 0, 6, 18, 14);
  const PHASES = [
    [1.84, "New Moon"], [5.53, "Waxing Crescent"], [9.22, "First Quarter"],
    [12.91, "Waxing Gibbous"], [16.61, "Full Moon"], [20.30, "Waning Gibbous"],
    [23.99, "Last Quarter"], [27.68, "Waning Crescent"], [99, "New Moon"],
  ];

  function moonPhase(date) {
    let age = ((date.valueOf() - KNOWN_NEW) / DAY_MS) % SYNODIC;
    if (age < 0) age += SYNODIC;
    const fraction = age / SYNODIC;                       // 0 new, 0.5 full
    const illumination = (1 - Math.cos(2 * Math.PI * fraction)) / 2;
    const name = PHASES.find(([limit]) => age < limit)[1];
    return { age, fraction, illumination, name, waxing: fraction < 0.5 };
  }

  // SVG path for the lit part of a moon of radius r centered at (0,0).
  function moonPath(fraction, r) {
    const waxing = fraction < 0.5;
    const k = (1 - Math.cos(2 * Math.PI * fraction)) / 2;
    const rx = Math.abs(Math.cos(2 * Math.PI * fraction)) * r;
    const outerSweep = waxing ? 1 : 0;                    // lit edge: right when waxing
    const termSweep = waxing ? (k < 0.5 ? 0 : 1) : (k < 0.5 ? 1 : 0);
    return `M 0 ${-r} A ${r} ${r} 0 0 ${outerSweep} 0 ${r} A ${rx.toFixed(2)} ${r} 0 0 ${termSweep} 0 ${-r} Z`;
  }

  const api = { sunTimes, moonPhase, moonPath };
  if (typeof module !== "undefined") module.exports = api; else root.Astro = api;
})(this);
