/**
 * StarFinder — Astronomical Coordinate & Push-To Math Module
 * Pure ES6, zero dependencies. Based on Jean Meeus ("Astronomical Algorithms").
 */

const DEG2RAD = Math.PI / 180;
const RAD2DEG = 180 / Math.PI;

export function degToRad(deg) {
  return deg * DEG2RAD;
}

export function radToDeg(rad) {
  return rad * RAD2DEG;
}

export function normalizeDeg(deg) {
  const r = deg % 360;
  return r < 0 ? r + 360 : r;
}

export function clamp(val, min, max) {
  return Math.min(max, Math.max(min, val));
}

/**
 * Convert a JavaScript Date (or ISO string/timestamp) to Julian Day (JD).
 * Exact for Gregorian calendar dates (Unix Epoch 1970-01-01T00:00:00Z = JD 2440587.5).
 * @param {Date|string|number} date
 * @returns {number} Julian Day
 */
export function dateToJD(date = new Date()) {
  const d = date instanceof Date ? date : new Date(date);
  return d.getTime() / 86400000 + 2440587.5;
}

/**
 * Greenwich Mean Sidereal Time (GMST) in degrees [0, 360).
 * Meeus, Astronomical Algorithms, Eq. 12.4.
 * @param {number} jd Julian Day
 * @returns {number} GMST in degrees
 */
export function gmstDegrees(jd) {
  const T = (jd - 2451545.0) / 36525.0;
  const gmst =
    280.46061837 +
    360.98564736629 * (jd - 2451545.0) +
    0.000387933 * T * T -
    (T * T * T) / 38710000.0;
  return normalizeDeg(gmst);
}

/**
 * Local Sidereal Time (LST) in degrees [0, 360).
 * East longitude is positive.
 * @param {number} jd Julian Day
 * @param {number} lonDeg Observer longitude in degrees (East positive)
 * @returns {number} LST in degrees
 */
export function lstDegrees(jd, lonDeg) {
  return normalizeDeg(gmstDegrees(jd) + lonDeg);
}

/**
 * Convert J2000 Equatorial coordinates (RA, Dec) to local Horizontal (Alt, Az).
 * Azimuth is measured North = 0°, East = 90°, South = 180°, West = 270°.
 * @param {number} raDeg Right Ascension in degrees [0, 360)
 * @param {number} decDeg Declination in degrees [-90, +90]
 * @param {number} latDeg Observer latitude in degrees [-90, +90]
 * @param {number} lonDeg Observer longitude in degrees (East positive)
 * @param {Date|string|number} date Observation UTC time
 * @returns {{ alt: number, az: number }} Altitude and Azimuth in degrees
 */
export function raDecToAltAz(raDeg, decDeg, latDeg, lonDeg, date = new Date()) {
  const jd = dateToJD(date);
  const lst = lstDegrees(jd, lonDeg);
  const haRad = degToRad(normalizeDeg(lst - raDeg));
  const decRad = degToRad(decDeg);
  const latRad = degToRad(latDeg);

  const sinAlt =
    Math.sin(decRad) * Math.sin(latRad) +
    Math.cos(decRad) * Math.cos(latRad) * Math.cos(haRad);
  const alt = radToDeg(Math.asin(clamp(sinAlt, -1, 1)));

  const y = -Math.sin(haRad) * Math.cos(decRad);
  const x =
    Math.sin(decRad) * Math.cos(latRad) -
    Math.cos(decRad) * Math.sin(latRad) * Math.cos(haRad);
  const az = normalizeDeg(radToDeg(Math.atan2(y, x)));

  return { alt, az };
}

/**
 * Inverse conversion: local Horizontal (Alt, Az) to Equatorial (RA, Dec).
 * @param {number} altDeg Altitude in degrees [-90, +90]
 * @param {number} azDeg Azimuth in degrees [0, 360) (North = 0°, East = 90°)
 * @param {number} latDeg Observer latitude in degrees
 * @param {number} lonDeg Observer longitude in degrees (East positive)
 * @param {Date|string|number} date Observation UTC time
 * @returns {{ ra: number, dec: number }} RA [0, 360) and Dec [-90, +90] in degrees
 */
export function altAzToRaDec(altDeg, azDeg, latDeg, lonDeg, date = new Date()) {
  const jd = dateToJD(date);
  const lst = lstDegrees(jd, lonDeg);
  const altRad = degToRad(altDeg);
  const azRad = degToRad(azDeg);
  const latRad = degToRad(latDeg);

  const sinDec =
    Math.sin(altRad) * Math.sin(latRad) +
    Math.cos(altRad) * Math.cos(latRad) * Math.cos(azRad);
  const dec = radToDeg(Math.asin(clamp(sinDec, -1, 1)));

  const y = -Math.sin(azRad) * Math.cos(altRad);
  const x =
    Math.sin(altRad) * Math.cos(latRad) -
    Math.cos(altRad) * Math.sin(latRad) * Math.cos(azRad);
  const haDeg = radToDeg(Math.atan2(y, x));
  const ra = normalizeDeg(lst - haDeg);

  return { ra, dec };
}

/**
 * Great-circle angular separation between two horizontal positions (Haversine formula).
 * Numerically accurate even at sub-arcminute separations.
 * @param {number} az1
 * @param {number} alt1
 * @param {number} az2
 * @param {number} alt2
 * @returns {number} Angular separation in degrees [0, 180]
 */
export function angularSeparation(az1, alt1, az2, alt2) {
  const dAlt = degToRad(alt2 - alt1);
  const dAz = degToRad(az2 - az1);
  const a1 = degToRad(alt1);
  const a2 = degToRad(alt2);
  const h =
    Math.sin(dAlt / 2) ** 2 +
    Math.cos(a1) * Math.cos(a2) * Math.sin(dAz / 2) ** 2;
  return radToDeg(2 * Math.asin(Math.min(1, Math.sqrt(h))));
}

/**
 * Shortest-path azimuth delta from currentAz to targetAz in (-180, +180].
 * Positive = slew clockwise (Right / Eastward); Negative = counter-clockwise (Left).
 * @param {number} currentAz
 * @param {number} targetAz
 * @returns {number} Delta azimuth in degrees
 */
export function deltaAz(currentAz, targetAz) {
  const d = ((targetAz - currentAz + 540) % 360) - 180;
  return d === -180 ? 180 : d;
}

/**
 * Altitude delta from currentAlt to targetAlt.
 * Positive = slew Up; Negative = slew Down.
 * @param {number} currentAlt
 * @param {number} targetAlt
 * @returns {number} Delta altitude in degrees
 */
export function deltaAlt(currentAlt, targetAlt) {
  return targetAlt - currentAlt;
}

/**
 * Compute 1-Star Digital Calibration (Offset Sync) between plate-solved finder position
 * and the known position of the star centered in the main telescope eyepiece.
 * @param {{ alt: number, az: number }} solvedAltAz Raw plate-solved Alt/Az
 * @param {{ alt: number, az: number }} starAltAz True star Alt/Az at alignment instant
 * @param {string} [starName=''] Alignment star label
 * @returns {{ dAz: number, dAlt: number, starName: string, timestamp: string }}
 */
export function computeAlignmentOffset(solvedAltAz, starAltAz, starName = '') {
  return {
    dAz: deltaAz(solvedAltAz.az, starAltAz.az),
    dAlt: starAltAz.alt - solvedAltAz.alt,
    starName,
    timestamp: new Date().toISOString(),
  };
}

/**
 * Apply stored 1-Star alignment offset to a raw plate-solved Alt/Az.
 * @param {{ alt: number, az: number }} solvedAltAz
 * @param {{ dAz: number, dAlt: number }|null} offset
 * @returns {{ alt: number, az: number }}
 */
export function applyAlignmentOffset(solvedAltAz, offset) {
  if (!offset) {
    return {
      alt: clamp(solvedAltAz.alt, -90, 90),
      az: normalizeDeg(solvedAltAz.az),
    };
  }
  return {
    alt: clamp(solvedAltAz.alt + (offset.dAlt || 0), -90, 90),
    az: normalizeDeg(solvedAltAz.az + (offset.dAz || 0)),
  };
}

/**
 * Format Right Ascension (degrees) as "HHh MMm SSs".
 * @param {number} raDeg
 * @returns {string}
 */
export function formatRA(raDeg) {
  if (!Number.isFinite(raDeg)) return '--h --m --s';
  const totalSec = Math.round((normalizeDeg(raDeg) / 15) * 3600);
  const h = Math.floor(totalSec / 3600) % 24;
  const m = Math.floor((totalSec % 3600) / 60);
  const s = totalSec % 60;
  return `${String(h).padStart(2, '0')}h ${String(m).padStart(2, '0')}m ${String(s).padStart(2, '0')}s`;
}

/**
 * Format Declination (degrees) as "+DD° MM' SS\"".
 * @param {number} decDeg
 * @returns {string}
 */
export function formatDec(decDeg) {
  if (!Number.isFinite(decDeg)) return "--° --' --\"";
  const sign = decDeg < 0 ? '-' : '+';
  const totalSec = Math.round(Math.abs(decDeg) * 3600);
  const d = Math.floor(totalSec / 3600);
  const m = Math.floor((totalSec % 3600) / 60);
  const s = totalSec % 60;
  return `${sign}${String(d).padStart(2, '0')}° ${String(m).padStart(2, '0')}' ${String(s).padStart(2, '0')}"`;
}

/**
 * Format an angle in degrees as "DD° MM'" (with optional sign).
 * @param {number} deg
 * @param {boolean} [signed=false]
 * @returns {string}
 */
export function formatDegArcmin(deg, signed = false) {
  if (!Number.isFinite(deg)) return "--° --'";
  const sign = signed ? (deg < 0 ? '-' : '+') : deg < 0 ? '-' : '';
  const totalMin = Math.round(Math.abs(deg) * 60);
  const d = Math.floor(totalMin / 60);
  const m = totalMin % 60;
  return `${sign}${d}° ${String(m).padStart(2, '0')}'`;
}

/**
 * Format a compact decimal degree string (e.g. "45.3°").
 * @param {number} deg
 * @param {number} [decimals=1]
 * @returns {string}
 */
export function formatDeg(deg, decimals = 1) {
  if (!Number.isFinite(deg)) return '--°';
  return `${deg.toFixed(decimals)}°`;
}
