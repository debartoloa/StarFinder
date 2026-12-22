// =========================================================
// STARFINDER - GUSCIO RASPBERRY PI 2B+ CON TORRETTA CAM
// Versione completa da zero: torretta chiusa + porte RPi 3D
// =========================================================

/* [Cosa visualizzare] */
mostra_base      = true;
mostra_coperchio = true;
mostra_torretta  = true;
mostra_raspberry = true;  // Anteprima PCB + LAN + 4 USB + Micro-USB (false per STL)
mostra_obiettivo = true;  // Anteprima lente 3.6mm IR (false per STL)
ruota_assieme_z  = 0;     // 0 = standard | 180 = porte LAN/USB in primo piano

/* [Dimensioni Principali Scatola (mm)] */
lungh_ext          = 91.0; // Asse X (lato lungo)
largh_ext          = 62.0; // Asse Y (lato corto)
alt_base           = 24.0; // Altezza corpo base
raggio_angoli      = 5.0;  // Raggio spigoli esterni
spessore_parete    = 2.0;  // Spessore pareti base
spessore_coperchio = 2.0;  // Spessore coperchio

/* [Tolleranze Incastro (Lip & Groove)] */
tolleranza = 0.25;
alt_labbro = 1.5;

/* [Porte LAN + 4 USB (Lato X+)] */
quota_z_porte = 3.5;
lan_larg      = 16.5;
lan_alt       = 14.5;
lan_y         = -19.0;
usb_larg      = 15.0;
usb_alt       = 16.0;
usb1_y        = -0.5;
usb2_y        = 16.5;

/* [Torretta Fotocamera (mm)] */
cam_x_pos            = -6.0;
cam_y_pos            = 0.0;
cam_larg             = 29.0; // Larghezza esterna (Y)
cam_prof             = 24.0; // Profondita base (X)
cam_alt              = 29.0; // Altezza totale
spessore_tetto_piano = 8.0;  // Tratto piano superiore
altezza_retro        = 14.0; // Altezza parete verticale posteriore
cam_parete           = 2.2;  // Spessore pareti torretta
cam_piastra_sp       = 3.0;  // Spessore piastrina frontale
cam_rot_z            = 180;  // 180 = lente opposta a LAN/USB

/* [Obiettivo 3.6mm IR] */
diam_foro_lente = 14.5;
diam_lente_ext  = 16.0;
lungh_lente     = 14.0;

$fn = 64;

// =========================================================
// UTILITA: PARALLELEPIPEDO ARROTONDATO
// =========================================================
module box_arrotondato(x, y, z, r) {
    hull() {
        for (px = [-x/2 + r, x/2 - r])
            for (py = [-y/2 + r, y/2 - r])
                translate([px, py, 0])
                    cylinder(h = z, r = r);
    }
}

// =========================================================
// 1. BASE DEL GUSCIO
// =========================================================
module base_guscio() {
    difference() {
        box_arrotondato(lungh_ext, largh_ext, alt_base, raggio_angoli);

        // Svuotamento interno
        translate([0, 0, spessore_parete])
            box_arrotondato(
                lungh_ext - spessore_parete * 2,
                largh_ext - spessore_parete * 2,
                alt_base,
                max(1, raggio_angoli - spessore_parete)
            );

        // Fori passanti LAN + 2 blocchi doppia USB (lato X+)
        translate([lungh_ext/2 - 10, lan_y - lan_larg/2, quota_z_porte])
            cube([16, lan_larg, lan_alt]);
        translate([lungh_ext/2 - 10, usb1_y - usb_larg/2, quota_z_porte])
            cube([16, usb_larg, usb_alt]);
        translate([lungh_ext/2 - 10, usb2_y - usb_larg/2, quota_z_porte])
            cube([16, usb_larg, usb_alt]);

        // Foro Micro-USB alimentazione (lato Y-)
        translate([-30.5, -largh_ext/2 - 6, 4.0])
            cube([11.0, 14.0, 7.0]);
    }
}

// =========================================================
// 2. COPERCHIO SUPERIORE
// =========================================================
module coperchio_guscio() {
    difference() {
        union() {
            box_arrotondato(lungh_ext, largh_ext, spessore_coperchio, raggio_angoli);

            // Labbro d'incastro inferiore
            difference() {
                translate([0, 0, -alt_labbro])
                    box_arrotondato(
                        lungh_ext - spessore_parete * 2 - tolleranza * 2,
                        largh_ext - spessore_parete * 2 - tolleranza * 2,
                        alt_labbro,
                        max(1, raggio_angoli - spessore_parete - tolleranza)
                    );
                translate([0, 0, -alt_labbro - 0.5])
                    box_arrotondato(
                        lungh_ext - spessore_parete * 4 - tolleranza * 2,
                        largh_ext - spessore_parete * 4 - tolleranza * 2,
                        alt_labbro + 1,
                        max(1, raggio_angoli - spessore_parete * 2)
                    );
            }
        }

        // Feritoia passante per cavo flat sotto la torretta
        translate([cam_x_pos - 6, cam_y_pos - 10, -alt_labbro - 1])
            cube([12, 20, spessore_coperchio + alt_labbro + 2]);
    }
}

// =========================================================
// 3. TORRETTA FOTOCAMERA (Ricreata da zero, fianchi chiusi)
// =========================================================
module profilo_esterno_2d() {
    polygon(points = [
        [0, 0],
        [cam_prof, 0],
        [cam_prof, cam_alt],
        [cam_prof - spessore_tetto_piano, cam_alt],
        [0, altezza_retro]
    ]);
}

module profilo_interno_2d(w) {
    // Arretrato rispetto allo scivolo per mantenere spessore costante
    polygon(points = [
        [w, 0],
        [cam_prof + 1, 0],
        [cam_prof + 1, cam_alt - w],
        [cam_prof - spessore_tetto_piano - w * 0.4, cam_alt - w],
        [w, max(2, altezza_retro - w * 1.2)]
    ]);
}

module torretta_camera() {
    // Corpo principale: estruso pieno e scavato solo all'interno (fianchi chiusi)
    difference() {
        translate([-cam_prof/2, cam_larg/2, 0])
            rotate([90, 0, 0])
            linear_extrude(height = cam_larg)
                profilo_esterno_2d();

        translate([-cam_prof/2, (cam_larg - cam_parete * 2)/2, -0.5])
            rotate([90, 0, 0])
            linear_extrude(height = cam_larg - cam_parete * 2)
                profilo_interno_2d(cam_parete);
    }

    // Piastrina frontale porta-lente a filo con la torretta
    difference() {
        translate([cam_prof/2, -cam_larg/2, 0])
            cube([cam_piastra_sp, cam_larg, cam_alt]);

        translate([cam_prof/2 - 1, 0, cam_alt * 0.56])
            rotate([0, 90, 0])
            cylinder(h = cam_piastra_sp + 2, d = diam_foro_lente);
    }
}

// =========================================================
// 4. ANTEPRIMA RASPBERRY PI 2B+ (PCB + LAN + 4 USB + Micro-USB)
// =========================================================
module blocco_doppia_usb(pos_y) {
    x_port = lungh_ext/2 - 18.0;
    // Involucro metallico
    color("#c0c5ce")
        translate([x_port, pos_y - (usb_larg - 1.2)/2, quota_z_porte + 0.4])
        difference() {
            cube([17.5, usb_larg - 1.2, usb_alt - 0.8]);
            // Fessura USB inferiore
            translate([3, 1.2, 1.5])
                cube([16, usb_larg - 3.6, 5.2]);
            // Fessura USB superiore
            translate([3, 1.2, 8.5])
                cube([16, usb_larg - 3.6, 5.2]);
        }
    // Linguette interne nere delle 2 porte USB
    color("#222222") {
        translate([x_port + 6, pos_y - 5.2, quota_z_porte + 4.4])
            cube([10, 10.4, 1.4]);
        translate([x_port + 6, pos_y - 5.2, quota_z_porte + 11.4])
            cube([10, 10.4, 1.4]);
    }
}

module raspberry_anteprima() {
    // PCB verde interno
    color("#2e7d32")
        translate([-42.5, -28.0, spessore_parete + 0.4])
        cube([85.0, 56.0, 1.6]);

    // Porta LAN RJ45
    x_lan = lungh_ext/2 - 21.5;
    color("#c0c5ce")
        translate([x_lan, lan_y - (lan_larg - 1.0)/2, quota_z_porte + 0.4])
        difference() {
            cube([21.0, lan_larg - 1.0, lan_alt - 0.8]);
            // Cavità RJ45
            translate([5, 1.8, 2.0])
                cube([17, lan_larg - 4.6, lan_alt - 4.2]);
        }
    color("#1b1b1b")
        translate([x_lan + 5, lan_y - (lan_larg - 4.8)/2, quota_z_porte + 2.5])
        cube([12, lan_larg - 4.8, lan_alt - 4.4]);

    // 4 Porte USB (2 blocchi doppi impilati)
    blocco_doppia_usb(usb1_y);
    blocco_doppia_usb(usb2_y);

    // Porta Micro-USB laterale (lato Y-)
    color("#c0c5ce")
        translate([-29.0, -largh_ext/2 + 1.2, 4.8])
        difference() {
            cube([8.0, 6.0, 3.6]);
            translate([0.8, -1, 0.7])
                cube([6.4, 5.0, 2.2]);
        }
}

// =========================================================
// 5. OBIETTIVO 3.6mm IR (solo anteprima)
// =========================================================
module obiettivo_anteprima() {
    translate([cam_prof/2 + cam_piastra_sp, 0, cam_alt * 0.56])
        rotate([0, 90, 0]) {
            color("#1e1e1e") {
                cylinder(h = lungh_lente * 0.5, d = diam_lente_ext - 1.5);
                translate([0, 0, lungh_lente * 0.5])
                    cylinder(h = lungh_lente * 0.5, d = diam_lente_ext);
            }
            color("#2d4a6a")
                translate([0, 0, lungh_lente - 0.5])
                cylinder(h = 1.0, d = diam_lente_ext * 0.55);
        }
}

// =========================================================
// ASSEMBLAGGIO FINALE
// =========================================================
rotate([0, 0, ruota_assieme_z]) {
    if (mostra_base) {
        color("#e8eaed") base_guscio();
    }

    if (mostra_raspberry) {
        raspberry_anteprima();
    }

    if (mostra_coperchio) {
        color("#f3f4f6")
            translate([0, 0, alt_base])
            coperchio_guscio();
    }

    if (mostra_torretta) {
        color("#eef0f3")
            translate([cam_x_pos, cam_y_pos, alt_base + spessore_coperchio])
            rotate([0, 0, cam_rot_z])
            torretta_camera();
    }

    if (mostra_obiettivo) {
        translate([cam_x_pos, cam_y_pos, alt_base + spessore_coperchio])
            rotate([0, 0, cam_rot_z])
            obiettivo_anteprima();
    }
}