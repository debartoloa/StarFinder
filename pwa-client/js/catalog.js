/**
 * StarFinder — Complete Offline Astronomical Catalog & Planetary Ephemeris
 * - All 110 Messier objects (M1–M110) with J2000 RA/Dec, mag, constellation, Italian common names
 * - 20 notable NGC / Caldwell deep-sky objects
 * - 16 bright alignment stars for 1-Star Offset Sync
 * - Dynamic low-precision Meeus/Schlyter planetary & Lunar ephemeris (computePlanets)
 */

import { dateToJD, degToRad, radToDeg, normalizeDeg } from './astro_math.js';

/**
 * Compact tuple expansion for Messier & NGC objects:
 * [id, name, commonName, type, constellation, raDeg, decDeg, mag, category]
 */
const MESSIER_RAW = [
  ['M1', 'M1', 'Nebulosa del Granchio', 'Resto di Supernova', 'Tau', 83.633, 22.015, 8.4],
  ['M2', 'M2', 'Ammasso dell\'Acquario', 'Ammasso Globulare', 'Aqr', 323.363, -0.823, 6.5],
  ['M3', 'M3', 'Ammasso dei Cani da Caccia', 'Ammasso Globulare', 'CVn', 205.548, 28.377, 6.2],
  ['M4', 'M4', 'Ammasso dello Scorpione', 'Ammasso Globulare', 'Sco', 245.897, -26.526, 5.6],
  ['M5', 'M5', 'Ammasso del Serpente', 'Ammasso Globulare', 'Ser', 229.638, 2.081, 5.6],
  ['M6', 'M6', 'Ammasso della Farfalla', 'Ammasso Aperto', 'Sco', 265.083, -32.253, 4.2],
  ['M7', 'M7', 'Ammasso di Tolomeo', 'Ammasso Aperto', 'Sco', 268.463, -34.793, 3.3],
  ['M8', 'M8', 'Nebulosa Laguna', 'Nebulosa', 'Sgr', 270.921, -24.387, 6.0],
  ['M9', 'M9', 'Ammasso di Ofiuco', 'Ammasso Globulare', 'Oph', 259.799, -18.516, 7.7],
  ['M10', 'M10', 'Ammasso Globulare M10', 'Ammasso Globulare', 'Oph', 254.288, -4.100, 6.6],
  ['M11', 'M11', 'Ammasso dell\'Anatra Selvatica', 'Ammasso Aperto', 'Sct', 282.771, -6.267, 5.8],
  ['M12', 'M12', 'Ammasso Globulare M12', 'Ammasso Globulare', 'Oph', 251.809, -1.949, 6.7],
  ['M13', 'M13', 'Grande Ammasso di Ercole', 'Ammasso Globulare', 'Her', 250.423, 36.461, 5.8],
  ['M14', 'M14', 'Ammasso Globulare M14', 'Ammasso Globulare', 'Oph', 264.400, -3.246, 7.6],
  ['M15', 'M15', 'Ammasso di Pegaso', 'Ammasso Globulare', 'Peg', 322.493, 12.167, 6.2],
  ['M16', 'M16', 'Nebulosa Aquila', 'Nebulosa', 'Ser', 274.700, -13.807, 6.0],
  ['M17', 'M17', 'Nebulosa Omega / Cigno', 'Nebulosa', 'Sgr', 275.196, -16.177, 6.0],
  ['M18', 'M18', 'Ammasso del Cigno Nero', 'Ammasso Aperto', 'Sgr', 274.992, -17.102, 7.5],
  ['M19', 'M19', 'Ammasso Globulare M19', 'Ammasso Globulare', 'Oph', 255.657, -26.268, 6.8],
  ['M20', 'M20', 'Nebulosa Trifida', 'Nebulosa', 'Sgr', 270.675, -23.030, 6.3],
  ['M21', 'M21', 'Ammasso Aperto M21', 'Ammasso Aperto', 'Sgr', 271.154, -22.490, 6.5],
  ['M22', 'M22', 'Grande Ammasso del Sagittario', 'Ammasso Globulare', 'Sgr', 279.100, -23.905, 5.1],
  ['M23', 'M23', 'Ammasso Aperto M23', 'Ammasso Aperto', 'Sgr', 269.267, -18.985, 5.5],
  ['M24', 'M24', 'Nube Stellare del Sagittario', 'Nube Stellare', 'Sgr', 274.225, -18.550, 4.6],
  ['M25', 'M25', 'Ammasso Aperto M25', 'Ammasso Aperto', 'Sgr', 277.950, -19.117, 4.6],
  ['M26', 'M26', 'Ammasso dello Scudo', 'Ammasso Aperto', 'Sct', 281.321, -9.383, 8.0],
  ['M27', 'M27', 'Nebulosa Manubrio (Dumbbell)', 'Nebulosa Planetaria', 'Vul', 299.902, 22.721, 7.4],
  ['M28', 'M28', 'Ammasso Globulare M28', 'Ammasso Globulare', 'Sgr', 276.137, -24.870, 6.8],
  ['M29', 'M29', 'Torre di Raffreddamento', 'Ammasso Aperto', 'Cyg', 305.983, 38.523, 7.1],
  ['M30', 'M30', 'Ammasso del Capricorno', 'Ammasso Globulare', 'Cap', 325.092, -23.180, 7.2],
  ['M31', 'M31', 'Galassia di Andromeda', 'Galassia', 'And', 10.685, 41.269, 3.4],
  ['M32', 'M32', 'Satellite di Andromeda M32', 'Galassia', 'And', 10.674, 40.865, 8.1],
  ['M33', 'M33', 'Galassia del Triangolo', 'Galassia', 'Tri', 23.462, 30.660, 5.7],
  ['M34', 'M34', 'Ammasso a Spirale di Perseo', 'Ammasso Aperto', 'Per', 40.531, 42.746, 5.5],
  ['M35', 'M35', 'Ammasso dei Gemelli', 'Ammasso Aperto', 'Gem', 92.225, 24.333, 5.3],
  ['M36', 'M36', 'Ammasso Girandola (Auriga)', 'Ammasso Aperto', 'Aur', 84.075, 34.135, 6.3],
  ['M37', 'M37', 'Ammasso Sale e Pepe', 'Ammasso Aperto', 'Aur', 88.075, 32.553, 6.2],
  ['M38', 'M38', 'Ammasso Stella Marina', 'Ammasso Aperto', 'Aur', 82.167, 35.855, 7.4],
  ['M39', 'M39', 'Ammasso del Cigno M39', 'Ammasso Aperto', 'Cyg', 322.954, 48.433, 4.6],
  ['M40', 'M40', 'Winnecke 4 (Stella Doppia)', 'Stella Doppia', 'UMa', 185.552, 58.083, 8.4],
  ['M41', 'M41', 'Piccolo Alveare', 'Ammasso Aperto', 'CMa', 101.504, -20.757, 4.5],
  ['M42', 'M42', 'Grande Nebulosa di Orione', 'Nebulosa', 'Ori', 83.822, -5.391, 4.0],
  ['M43', 'M43', 'Nebulosa di De Mairan', 'Nebulosa', 'Ori', 83.881, -5.267, 9.0],
  ['M44', 'M44', 'Presepe (Alveare)', 'Ammasso Aperto', 'Cnc', 130.100, 19.667, 3.7],
  ['M45', 'M45', 'Pleiadi (Sette Sorelle)', 'Ammasso Aperto', 'Tau', 56.750, 24.117, 1.6],
  ['M46', 'M46', 'Ammasso della Poppa M46', 'Ammasso Aperto', 'Pup', 115.446, -14.810, 6.0],
  ['M47', 'M47', 'Ammasso della Poppa M47', 'Ammasso Aperto', 'Pup', 114.150, -14.483, 4.4],
  ['M48', 'M48', 'Ammasso dell\'Idra', 'Ammasso Aperto', 'Hya', 123.429, -5.750, 5.5],
  ['M49', 'M49', 'Galassia Ellittica M49', 'Galassia', 'Vir', 187.445, 8.000, 8.4],
  ['M50', 'M50', 'Ammasso a Forma di Cuore', 'Ammasso Aperto', 'Mon', 105.696, -8.338, 5.9],
  ['M51', 'M51', 'Galassia Vortice (Whirlpool)', 'Galassia', 'CVn', 202.470, 47.195, 8.4],
  ['M52', 'M52', 'Ammasso di Cassiopea M52', 'Ammasso Aperto', 'Cas', 351.200, 61.593, 5.0],
  ['M53', 'M53', 'Ammasso della Chioma', 'Ammasso Globulare', 'Com', 198.230, 18.168, 7.6],
  ['M54', 'M54', 'Ammasso Globulare M54', 'Ammasso Globulare', 'Sgr', 283.764, -30.480, 7.6],
  ['M55', 'M55', 'Ammasso Spettro', 'Ammasso Globulare', 'Sgr', 294.999, -30.965, 6.3],
  ['M56', 'M56', 'Ammasso della Lira', 'Ammasso Globulare', 'Lyr', 289.148, 30.183, 8.3],
  ['M57', 'M57', 'Nebulosa Anello (Ring)', 'Nebulosa Planetaria', 'Lyr', 283.396, 33.029, 8.8],
  ['M58', 'M58', 'Galassia della Vergine M58', 'Galassia', 'Vir', 189.431, 11.818, 9.7],
  ['M59', 'M59', 'Galassia Ellittica M59', 'Galassia', 'Vir', 190.509, 11.647, 9.6],
  ['M60', 'M60', 'Galassia Ellittica M60', 'Galassia', 'Vir', 190.917, 11.553, 8.8],
  ['M61', 'M61', 'Galassia Spirale M61', 'Galassia', 'Vir', 185.479, 4.474, 9.7],
  ['M62', 'M62', 'Ammasso Globulare M62', 'Ammasso Globulare', 'Oph', 255.303, -30.114, 6.5],
  ['M63', 'M63', 'Galassia Girasole', 'Galassia', 'CVn', 198.955, 42.029, 8.6],
  ['M64', 'M64', 'Galassia Occhio Nero', 'Galassia', 'Com', 194.182, 21.683, 8.5],
  ['M65', 'M65', 'Tripletto del Leone (M65)', 'Galassia', 'Leo', 169.733, 13.092, 9.3],
  ['M66', 'M66', 'Tripletto del Leone (M66)', 'Galassia', 'Leo', 170.063, 12.992, 8.9],
  ['M67', 'M67', 'Ammasso Cobra Reale', 'Ammasso Aperto', 'Cnc', 132.825, 11.800, 6.1],
  ['M68', 'M68', 'Ammasso dell\'Idra M68', 'Ammasso Globulare', 'Hya', 189.867, -26.744, 7.8],
  ['M69', 'M69', 'Ammasso Globulare M69', 'Ammasso Globulare', 'Sgr', 277.846, -32.348, 7.6],
  ['M70', 'M70', 'Ammasso Globulare M70', 'Ammasso Globulare', 'Sgr', 280.803, -32.292, 7.9],
  ['M71', 'M71', 'Ammasso della Freccia', 'Ammasso Globulare', 'Sge', 298.444, 18.779, 8.2],
  ['M72', 'M72', 'Ammasso Globulare M72', 'Ammasso Globulare', 'Aqr', 313.365, -12.537, 9.3],
  ['M73', 'M73', 'Asterismo dell\'Acquario', 'Asterismo', 'Aqr', 314.746, -12.633, 9.0],
  ['M74', 'M74', 'Galassia Fantasma', 'Galassia', 'Psc', 24.174, 15.783, 9.4],
  ['M75', 'M75', 'Ammasso Globulare M75', 'Ammasso Globulare', 'Sgr', 301.520, -21.922, 8.5],
  ['M76', 'M76', 'Piccola Nebulosa Manubrio', 'Nebulosa Planetaria', 'Per', 25.582, 51.575, 10.1],
  ['M77', 'M77', 'Galassia Calamaro (Cetus A)', 'Galassia', 'Cet', 40.670, -0.013, 8.9],
  ['M78', 'M78', 'Nebulosa a Riflessione M78', 'Nebulosa', 'Ori', 86.692, 0.079, 8.3],
  ['M79', 'M79', 'Ammasso della Lepre', 'Ammasso Globulare', 'Lep', 81.046, -24.525, 7.7],
  ['M80', 'M80', 'Ammasso Globulare M80', 'Ammasso Globulare', 'Sco', 244.260, -22.976, 7.3],
  ['M81', 'M81', 'Galassia di Bode', 'Galassia', 'UMa', 148.888, 69.065, 6.9],
  ['M82', 'M82', 'Galassia Sigaro', 'Galassia', 'UMa', 148.968, 69.680, 8.4],
  ['M83', 'M83', 'Girandola del Sud', 'Galassia', 'Hya', 204.254, -29.866, 7.5],
  ['M84', 'M84', 'Galassia della Vergine M84', 'Galassia', 'Vir', 186.266, 12.887, 9.1],
  ['M85', 'M85', 'Galassia Lenticolare M85', 'Galassia', 'Com', 186.350, 18.191, 9.1],
  ['M86', 'M86', 'Galassia della Vergine M86', 'Galassia', 'Vir', 186.549, 12.946, 8.9],
  ['M87', 'M87', 'Virgo A (Buco Nero Supermassiccio)', 'Galassia', 'Vir', 187.706, 12.391, 8.6],
  ['M88', 'M88', 'Galassia Spirale M88', 'Galassia', 'Com', 187.997, 14.420, 9.6],
  ['M89', 'M89', 'Galassia Ellittica M89', 'Galassia', 'Vir', 188.916, 12.556, 9.8],
  ['M90', 'M90', 'Galassia Spirale M90', 'Galassia', 'Vir', 189.208, 13.163, 9.5],
  ['M91', 'M91', 'Galassia Spirale Barrata M91', 'Galassia', 'Com', 188.860, 14.496, 10.2],
  ['M92', 'M92', 'Ammasso Globulare di Ercole M92', 'Ammasso Globulare', 'Her', 259.281, 43.136, 6.4],
  ['M93', 'M93', 'Ammasso della Farfalla (Poppa)', 'Ammasso Aperto', 'Pup', 116.125, -23.857, 6.0],
  ['M94', 'M94', 'Galassia Occhio di Gatto', 'Galassia', 'CVn', 192.721, 41.120, 8.2],
  ['M95', 'M95', 'Galassia del Leone M95', 'Galassia', 'Leo', 160.990, 11.704, 9.7],
  ['M96', 'M96', 'Galassia del Leone M96', 'Galassia', 'Leo', 161.691, 11.820, 9.2],
  ['M97', 'M97', 'Nebulosa Gufo (Owl)', 'Nebulosa Planetaria', 'UMa', 168.699, 55.019, 9.9],
  ['M98', 'M98', 'Galassia della Chioma M98', 'Galassia', 'Com', 183.451, 14.900, 10.1],
  ['M99', 'M99', 'Girandola della Chioma', 'Galassia', 'Com', 184.707, 14.416, 9.9],
  ['M100', 'M100', 'Galassia Specchio', 'Galassia', 'Com', 185.729, 15.822, 9.3],
  ['M101', 'M101', 'Galassia Girandola (Pinwheel)', 'Galassia', 'UMa', 210.802, 54.349, 7.9],
  ['M102', 'M102', 'Galassia Fuso (NGC 5866)', 'Galassia', 'Dra', 226.623, 55.763, 9.9],
  ['M103', 'M103', 'Ammasso di Cassiopea M103', 'Ammasso Aperto', 'Cas', 23.340, 60.658, 7.4],
  ['M104', 'M104', 'Galassia Sombrero', 'Galassia', 'Vir', 189.998, -11.623, 8.0],
  ['M105', 'M105', 'Galassia Ellittica M105', 'Galassia', 'Leo', 161.957, 12.582, 9.3],
  ['M106', 'M106', 'Galassia dei Cani da Caccia M106', 'Galassia', 'CVn', 184.740, 47.304, 8.4],
  ['M107', 'M107', 'Ammasso Crocifisso', 'Ammasso Globulare', 'Oph', 248.133, -13.054, 7.9],
  ['M108', 'M108', 'Galassia Tavola da Surf', 'Galassia', 'UMa', 167.879, 55.674, 10.0],
  ['M109', 'M109', 'Galassia Aspirapolvere', 'Galassia', 'UMa', 179.400, 53.375, 9.8],
  ['M110', 'M110', 'Satellite di Andromeda M110', 'Galassia', 'And', 10.092, 41.685, 8.5],
];

const NGC_CALDWELL_RAW = [
  ['NGC869', 'NGC 869 / C14', 'Doppio Ammasso di Perseo (h)', 'Ammasso Aperto', 'Per', 34.750, 57.133, 3.7],
  ['NGC884', 'NGC 884 / C14', 'Doppio Ammasso di Perseo (χ)', 'Ammasso Aperto', 'Per', 35.600, 57.150, 3.8],
  ['NGC7000', 'NGC 7000 / C20', 'Nebulosa Nord America', 'Nebulosa', 'Cyg', 314.750, 44.333, 4.0],
  ['NGC2244', 'NGC 2244 / C50', 'Nebulosa Rosetta', 'Nebulosa', 'Mon', 98.100, 4.950, 4.8],
  ['NGC6960', 'NGC 6960 / C34', 'Nebulosa Velo Ovest (Scopa della Strega)', 'Resto di Supernova', 'Cyg', 311.400, 30.717, 7.0],
  ['NGC6992', 'NGC 6992 / C33', 'Nebulosa Velo Est', 'Resto di Supernova', 'Cyg', 314.100, 31.717, 7.0],
  ['NGC4565', 'NGC 4565 / C38', 'Galassia Ago', 'Galassia', 'Com', 189.087, 25.987, 9.6],
  ['NGC253', 'NGC 253 / C65', 'Galassia dello Scultore', 'Galassia', 'Scl', 11.888, -25.288, 7.1],
  ['NGC2392', 'NGC 2392 / C39', 'Nebulosa Eschimese (Clown)', 'Nebulosa Planetaria', 'Gem', 112.295, 20.912, 9.2],
  ['NGC457', 'NGC 457 / C13', 'Ammasso Civetta / E.T.', 'Ammasso Aperto', 'Cas', 19.896, 58.290, 6.4],
  ['NGC7293', 'NGC 7293 / C63', 'Nebulosa Elica (Helix)', 'Nebulosa Planetaria', 'Aqr', 337.411, -20.837, 7.6],
  ['NGC7662', 'NGC 7662 / C22', 'Palla di Neve Blu', 'Nebulosa Planetaria', 'And', 351.474, 42.535, 8.3],
  ['NGC6543', 'NGC 6543 / C6', 'Nebulosa Occhio di Gatto', 'Nebulosa Planetaria', 'Dra', 269.639, 66.633, 8.1],
  ['NGC3242', 'NGC 3242 / C59', 'Fantasma di Giove', 'Nebulosa Planetaria', 'Hya', 156.192, -18.642, 7.8],
  ['NGC891', 'NGC 891 / C23', 'Galassia Scheggia d\'Argento', 'Galassia', 'And', 35.639, 42.349, 10.0],
  ['NGC6826', 'NGC 6826 / C15', 'Nebulosa Planetaria Lampeggiante', 'Nebulosa Planetaria', 'Cyg', 296.201, 50.525, 8.8],
  ['NGC4038', 'NGC 4038 / C60', 'Galassie Antenne', 'Galassia', 'Crv', 180.471, -18.867, 10.3],
  ['NGC2903', 'NGC 2903', 'Galassia Spirale del Leone', 'Galassia', 'Leo', 143.042, 21.501, 8.9],
  ['IC434', 'IC 434 / B33', 'Nebulosa Testa di Cavallo', 'Nebulosa', 'Ori', 85.250, -2.458, 7.3],
  ['NGC7009', 'NGC 7009 / C55', 'Nebulosa Saturno', 'Nebulosa Planetaria', 'Aqr', 316.045, -11.363, 8.0],
];

const STARS_RAW = [
  ['HIP11767', 'Polaris', 'Stella Polare (α UMi)', 'Stella', 'UMi', 37.9546, 89.2641, 1.98],
  ['HIP91262', 'Vega', 'Vega (α Lyr)', 'Stella', 'Lyr', 279.2347, 38.7837, 0.03],
  ['HIP69673', 'Arcturus', 'Arturo (α Boo)', 'Stella', 'Boo', 213.9153, 19.1824, -0.05],
  ['HIP32349', 'Sirius', 'Sirio (α CMa)', 'Stella', 'CMa', 101.2872, -16.7161, -1.46],
  ['HIP27989', 'Betelgeuse', 'Betelgeuse (α Ori)', 'Stella', 'Ori', 88.7929, 7.4071, 0.42],
  ['HIP24436', 'Rigel', 'Rigel (β Ori)', 'Stella', 'Ori', 78.6345, -8.2016, 0.13],
  ['HIP24608', 'Capella', 'Capella (α Aur)', 'Stella', 'Aur', 79.1723, 45.9980, 0.08],
  ['HIP97649', 'Altair', 'Altair (α Aql)', 'Stella', 'Aql', 297.6958, 8.8683, 0.76],
  ['HIP102098', 'Deneb', 'Deneb (α Cyg)', 'Stella', 'Cyg', 310.3580, 45.2803, 1.25],
  ['HIP21421', 'Aldebaran', 'Aldebaran (α Tau)', 'Stella', 'Tau', 68.9802, 16.5093, 0.86],
  ['HIP80763', 'Antares', 'Antares (α Sco)', 'Stella', 'Sco', 247.3519, -26.4320, 0.96],
  ['HIP65474', 'Spica', 'Spica (α Vir)', 'Stella', 'Vir', 201.2983, -11.1613, 0.97],
  ['HIP49669', 'Regulus', 'Regolo (α Leo)', 'Stella', 'Leo', 152.0929, 11.9672, 1.35],
  ['HIP37279', 'Procyon', 'Procione (α CMi)', 'Stella', 'CMi', 114.8255, 5.2250, 0.34],
  ['HIP37826', 'Pollux', 'Polluce (β Gem)', 'Stella', 'Gem', 116.3290, 28.0262, 1.14],
  ['HIP54061', 'Dubhe', 'Dubhe (α UMa)', 'Stella', 'UMa', 165.9319, 61.7510, 1.79],
];

function expandList(rawList, category) {
  return rawList.map(([id, name, commonName, type, constellation, ra, dec, mag]) => ({
    id,
    name,
    commonName,
    type,
    constellation,
    ra,
    dec,
    mag,
    category,
  }));
}

export const MESSIER_CATALOG = Object.freeze(expandList(MESSIER_RAW, 'Messier'));
export const NGC_CATALOG = Object.freeze(expandList(NGC_CALDWELL_RAW, 'NGC/Caldwell'));
export const ALIGNMENT_STARS = Object.freeze(expandList(STARS_RAW, 'Stelle'));

/**
 * Low-precision Solar System & Lunar Ephemeris (Paul Schlyter / Meeus elements).
 * Accuracy: ~0.02°–0.15° for planets and ~0.3° for Moon — well within wide-field finder & eyepiece.
 */
const PLANET_ELEMENTS = [
  {
    id: 'MERCURY',
    name: 'Mercurio',
    commonName: 'Pianeta Mercurio',
    mag: -0.4,
    N: [48.3313, 3.24587e-5],
    i: [7.0047, 5.00e-8],
    w: [29.1241, 1.01444e-5],
    a: 0.387098,
    e: [0.205635, 5.59e-10],
    M: [168.6562, 4.0923344368],
  },
  {
    id: 'VENUS',
    name: 'Venere',
    commonName: 'Pianeta Venere',
    mag: -4.1,
    N: [76.6799, 2.46590e-5],
    i: [3.3946, 2.75e-8],
    w: [54.8910, 1.38374e-5],
    a: 0.723330,
    e: [0.006773, -1.302e-9],
    M: [48.0052, 1.6021302244],
  },
  {
    id: 'MARS',
    name: 'Marte',
    commonName: 'Pianeta Rosso',
    mag: 0.4,
    N: [49.5574, 2.11081e-5],
    i: [1.8497, -1.78e-8],
    w: [286.5016, 2.92961e-5],
    a: 1.523688,
    e: [0.093405, 2.516e-9],
    M: [18.6021, 0.5240207766],
  },
  {
    id: 'JUPITER',
    name: 'Giove',
    commonName: 'Gigante Gassoso',
    mag: -2.4,
    N: [100.4542, 2.76854e-5],
    i: [1.3030, -1.557e-7],
    w: [273.8777, 1.64505e-5],
    a: 5.20256,
    e: [0.048498, 4.469e-9],
    M: [19.8950, 0.0830853001],
  },
  {
    id: 'SATURN',
    name: 'Saturno',
    commonName: 'Signore degli Anelli',
    mag: 0.5,
    N: [113.6634, 2.38980e-5],
    i: [2.4886, -1.081e-7],
    w: [339.3939, 2.97661e-5],
    a: 9.55475,
    e: [0.055546, -9.499e-9],
    M: [316.9670, 0.0334442282],
  },
  {
    id: 'URANUS',
    name: 'Urano',
    commonName: 'Gigante di Ghiaccio',
    mag: 5.7,
    N: [74.0005, 1.3978e-5],
    i: [0.7733, 1.9e-8],
    w: [96.6612, 3.0565e-5],
    a: 19.18171,
    e: [0.047318, 7.45e-9],
    M: [142.5905, 0.011725806],
  },
  {
    id: 'NEPTUNE',
    name: 'Nettuno',
    commonName: 'Pianeta Nettuno',
    mag: 7.8,
    N: [131.7806, 3.0173e-5],
    i: [1.7700, -2.55e-7],
    w: [272.8461, -6.027e-6],
    a: 30.05826,
    e: [0.008606, 2.15e-9],
    M: [260.2471, 0.005995147],
  },
];

function solveKepler(Mdeg, e) {
  const Mrad = degToRad(normalizeDeg(Mdeg));
  let E = Mrad + e * Math.sin(Mrad) * (1 + e * Math.cos(Mrad));
  for (let iter = 0; iter < 5; iter++) {
    const dE = (E - e * Math.sin(E) - Mrad) / (1 - e * Math.cos(E));
    E -= dE;
    if (Math.abs(dE) < 1e-6) break;
  }
  return E;
}

function sunHeliocentricPos(d) {
  const w = degToRad(normalizeDeg(282.9404 + 4.70935e-5 * d));
  const e = 0.016709 - 1.151e-9 * d;
  const M = normalizeDeg(356.0470 + 0.9856002585 * d);
  const E = solveKepler(M, e);
  const xv = Math.cos(E) - e;
  const yv = Math.sqrt(1 - e * e) * Math.sin(E);
  const v = Math.atan2(yv, xv);
  const r = Math.hypot(xv, yv);
  const lonSun = v + w;
  return {
    xs: r * Math.cos(lonSun),
    ys: r * Math.sin(lonSun),
    lonSunDeg: normalizeDeg(radToDeg(lonSun)),
    MsDeg: M,
  };
}

function eclipticToEquatorial(xe, ye, ze, obleclRad) {
  const xeq = xe;
  const yeq = ye * Math.cos(obleclRad) - ze * Math.sin(obleclRad);
  const zeq = ye * Math.sin(obleclRad) + ze * Math.cos(obleclRad);
  const ra = normalizeDeg(radToDeg(Math.atan2(yeq, xeq)));
  const dec = radToDeg(Math.atan2(zeq, Math.hypot(xeq, yeq)));
  return { ra, dec };
}

function computeMoon(d, sun, obleclRad) {
  const N = degToRad(normalizeDeg(125.1228 - 0.0529538083 * d));
  const i = degToRad(5.1454);
  const w = degToRad(normalizeDeg(318.0634 + 0.1643573223 * d));
  const a = 60.2666; // Earth radii
  const e = 0.054900;
  const Mdeg = normalizeDeg(115.3654 + 13.0649929509 * d);
  const E = solveKepler(Mdeg, e);

  const xv = a * (Math.cos(E) - e);
  const yv = a * Math.sqrt(1 - e * e) * Math.sin(E);
  const v = Math.atan2(yv, xv);
  const r = Math.hypot(xv, yv);

  const xh = r * (Math.cos(N) * Math.cos(v + w) - Math.sin(N) * Math.sin(v + w) * Math.cos(i));
  const yh = r * (Math.sin(N) * Math.cos(v + w) + Math.cos(N) * Math.sin(v + w) * Math.cos(i));
  const zh = r * (Math.sin(v + w) * Math.sin(i));

  let lon = radToDeg(Math.atan2(yh, xh));
  let lat = radToDeg(Math.atan2(zh, Math.hypot(xh, yh)));

  // Major lunar perturbations (evection, variation, annual equation)
  const Lm = normalizeDeg(radToDeg(N + w) + Mdeg);
  const D = degToRad(normalizeDeg(Lm - sun.lonSunDeg));
  const F = degToRad(normalizeDeg(Lm - radToDeg(N)));
  const Mm = degToRad(Mdeg);
  const Ms = degToRad(sun.MsDeg);

  lon +=
    -1.274 * Math.sin(Mm - 2 * D) +
    0.658 * Math.sin(2 * D) -
    0.186 * Math.sin(Ms) -
    0.059 * Math.sin(2 * Mm - 2 * D) -
    0.057 * Math.sin(Mm - 2 * D + Ms) +
    0.053 * Math.sin(Mm + 2 * D) +
    0.046 * Math.sin(2 * D - Ms) +
    0.041 * Math.sin(Mm - Ms);

  lat +=
    -0.173 * Math.sin(F - 2 * D) -
    0.055 * Math.sin(Mm - F - 2 * D) -
    0.046 * Math.sin(Mm + F - 2 * D) +
    0.033 * Math.sin(F + 2 * D);

  const lonRad = degToRad(lon);
  const latRad = degToRad(lat);
  const xe = Math.cos(lonRad) * Math.cos(latRad);
  const ye = Math.sin(lonRad) * Math.cos(latRad);
  const ze = Math.sin(latRad);

  const { ra, dec } = eclipticToEquatorial(xe, ye, ze, obleclRad);

  // Approximate illuminated fraction -> visual magnitude
  const elongation = normalizeDeg(lon - sun.lonSunDeg);
  const phase = (1 - Math.cos(degToRad(elongation))) / 2;
  const mag = Number((-12.7 + 4.5 * (1 - phase)).toFixed(1));

  return {
    id: 'MOON',
    name: 'Luna',
    commonName: `Luna (${Math.round(phase * 100)}% illum.)`,
    type: 'Satellite Naturale',
    constellation: 'Sol',
    ra,
    dec,
    mag,
    category: 'Pianeti',
  };
}

/**
 * Compute live J2000 equatorial positions for Moon + 7 major planets at the given Date.
 * @param {Date|string|number} [date=new Date()]
 * @returns {Array<object>}
 */
export function computePlanets(date = new Date()) {
  const jd = dateToJD(date);
  // Days since 1999 Dec 31 00:00 UTC (Schlyter epoch = JD 2451543.5)
  const d = jd - 2451543.5;
  const obleclRad = degToRad(23.4393 - 3.563e-7 * d);
  const sun = sunHeliocentricPos(d);

  const results = [computeMoon(d, sun, obleclRad)];

  for (const p of PLANET_ELEMENTS) {
    const N = degToRad(normalizeDeg(p.N[0] + p.N[1] * d));
    const inc = degToRad(p.i[0] + p.i[1] * d);
    const w = degToRad(normalizeDeg(p.w[0] + p.w[1] * d));
    const e = p.e[0] + p.e[1] * d;
    const Mdeg = normalizeDeg(p.M[0] + p.M[1] * d);
    const E = solveKepler(Mdeg, e);

    const xv = p.a * (Math.cos(E) - e);
    const yv = p.a * Math.sqrt(1 - e * e) * Math.sin(E);
    const v = Math.atan2(yv, xv);
    const r = Math.hypot(xv, yv);

    const xh = r * (Math.cos(N) * Math.cos(v + w) - Math.sin(N) * Math.sin(v + w) * Math.cos(inc));
    const yh = r * (Math.sin(N) * Math.cos(v + w) + Math.cos(N) * Math.sin(v + w) * Math.cos(inc));
    const zh = r * (Math.sin(v + w) * Math.sin(inc));

    // Geocentric ecliptic coordinates (Earth is at -sun)
    const xg = xh + sun.xs;
    const yg = yh + sun.ys;
    const zg = zh;

    const { ra, dec } = eclipticToEquatorial(xg, yg, zg, obleclRad);

    results.push({
      id: p.id,
      name: p.name,
      commonName: p.commonName,
      type: 'Pianeta',
      constellation: 'Sol',
      ra,
      dec,
      mag: p.mag,
      category: 'Pianeti',
    });
  }

  return results;
}

/**
 * Return the full combined catalog (Planets/Moon + Messier + NGC/Caldwell + Alignment Stars).
 * @param {Date} [date=new Date()]
 * @returns {Array<object>}
 */
export function getAllCatalogObjects(date = new Date()) {
  return [...computePlanets(date), ...MESSIER_CATALOG, ...NGC_CATALOG, ...ALIGNMENT_STARS];
}
