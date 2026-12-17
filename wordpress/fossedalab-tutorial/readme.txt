=== FOSSEDAlab Tutorial ===
Contributors: rpicos
Tags: education, electronics, microelectronics, tutorial
Requires at least: 5.8
Tested up to: 6.8
Requires PHP: 7.4
Stable tag: 0.7.0
License: Apache-2.0

The analog IC design flow with free tools and the IHP SG13G2 or SkyWater SKY130 open PDK, and a memristor crossbar track with openMemristorPDK.

== Description ==
A chaptered tutorial: an operational amplifier from schematic to
post-layout simulation, corners and Monte Carlo, with xschem, ngspice,
OpenVAF, KLayout and Magic, managed by the FOSSEDAlab Library Manager.

A second track: memristor crossbars (2x2 and 4x4) with openMemristorPDK,
from importing the PDK to simulating the layout.

The tutorial online: https://memristors.uib.es/index.php/education/fosslab/
Source: https://github.com/rpicos-uib/fossedalab

Shortcodes:
* [fossedalab_tutorial] all chapters with navigation (?fl=<slug> picks one)
* [fossedalab_tutorial start="simulation"] start at a chapter
* [fossedalab_chapter slug="admin"] one chapter alone
* pdk="sky130A" (either shortcode): that PDK's version, without a selector
* [fossedalab_tutorial track="memristor"] the memristor track

Tracks: a chapter with "track": "<name>" in content/chapters.json belongs
to that track (no "track": the main one). A PDK with the same "track" in
content/pdks.json is that track's PDK: its numbers and pictures
(content/img/mem_*.png) are used there, and the track has no selector.

PDKs: content/pdks.json lists the PDKs the tutorial has (the default
first). With more than one, readers choose at the top of the tutorial
(?fl_pdk=<pdk>, remembered in a cookie). A PDK's own version of a chapter
is content/pdk/<pdk>/<file>; its pictures content/img/<pdk>/; its numbers
content/values/<pdk>.json ({{v:key}} in a chapter). A chapter it has not
is shown with the default PDK, with a note.

Settings > FOSSEDAlab Tutorial: server name, install folder, course, contact.
Chapters are HTML files in content/, listed in content/chapters.json;
a chapter with "parent": "<slug>" is a part of that chapter (13.1, 13.2...).
