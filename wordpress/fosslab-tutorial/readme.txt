=== FOSSLab Tutorial ===
Contributors: rpicos
Tags: education, electronics, microelectronics, tutorial
Requires at least: 5.8
Tested up to: 6.8
Requires PHP: 7.4
Stable tag: 0.2.0
License: Apache-2.0

The analog IC design flow with free tools and the IHP SG13G2 open PDK.

== Description ==
A chaptered tutorial: an operational amplifier from schematic to
post-layout simulation, corners and Monte Carlo, with xschem, ngspice,
OpenVAF, KLayout and Magic, managed by the FOSSLab Library Manager.

The tutorial online: https://memristors.uib.es/index.php/education/fosslab/
Source: https://github.com/rpicos-uib/fosslab

Shortcodes:
* [fosslab_tutorial] all chapters with navigation (?fl=<slug> picks one)
* [fosslab_tutorial start="simulation"] start at a chapter
* [fosslab_chapter slug="admin"] one chapter alone

Settings > FOSSLab Tutorial: server name, install folder, course, contact.
Chapters are HTML files in content/, listed in content/chapters.json;
a chapter with "parent": "<slug>" is a part of that chapter (13.1, 13.2...).
