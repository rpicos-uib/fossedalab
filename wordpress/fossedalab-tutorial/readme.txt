=== FOSSEDAlab Tutorial ===
Contributors: rpicos
Tags: education, electronics, microelectronics, tutorial
Requires at least: 5.8
Tested up to: 6.8
Requires PHP: 7.4
Stable tag: 0.4.1
License: Apache-2.0

The analog IC design flow with free tools and the IHP SG13G2 or SkyWater SKY130 open PDK.

== Description ==
A chaptered tutorial: an operational amplifier from schematic to
post-layout simulation, corners and Monte Carlo, with xschem, ngspice,
OpenVAF, KLayout and Magic, managed by the FOSSEDAlab Library Manager.

The tutorial online: https://memristors.uib.es/index.php/education/fosslab/
Source: https://github.com/rpicos-uib/fossedalab

Shortcodes:
* [fossedalab_tutorial] all chapters with navigation (?fl=<slug> picks one)
* [fossedalab_tutorial start="simulation"] start at a chapter
* [fossedalab_chapter slug="admin"] one chapter alone
* pdk="sky130A" (either shortcode): that PDK's version, without a selector

PDKs: content/pdks.json lists the PDKs the tutorial has (the default
first). With more than one, readers choose at the top of the tutorial
(?fl_pdk=<pdk>, remembered in a cookie). A PDK's own version of a chapter
is content/pdk/<pdk>/<file>; its pictures content/img/<pdk>/; its numbers
content/values/<pdk>.json ({{v:key}} in a chapter). A chapter it has not
is shown with the default PDK, with a note.

Settings > FOSSEDAlab Tutorial: server name, install folder, course, contact.
Chapters are HTML files in content/, listed in content/chapters.json;
a chapter with "parent": "<slug>" is a part of that chapter (13.1, 13.2...).
