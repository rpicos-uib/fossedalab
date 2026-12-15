<?php
/**
 * The WordPress plugin, outside WordPress (the few WP functions it uses are
 * stubbed): renders every chapter, for every PDK the tutorial has.
 *
 *   php tests/test_plugin.php snapshot DIR   write the rendering of every chapter (IHP) to DIR
 *   php tests/test_plugin.php check DIR      compare with a snapshot, and check the PDK parts
 */

define( 'ABSPATH', '/' );
$GLOBALS['fl_get']    = array();
$GLOBALS['fl_cookie'] = array();

function plugin_dir_path( $f ) { return dirname( $f ) . '/'; }
function plugin_dir_url( $f ) { return 'https://example.org/wp-content/plugins/fossedalab-tutorial/'; }
function esc_html( $s ) { return htmlspecialchars( (string) $s, ENT_QUOTES ); }
function esc_attr( $s ) { return htmlspecialchars( (string) $s, ENT_QUOTES ); }
function esc_url( $s ) { return (string) $s; }
function esc_html__( $s, $d = '' ) { return esc_html( $s ); }
function esc_attr__( $s, $d = '' ) { return esc_attr( $s ); }
function __( $s, $d = '' ) { return $s; }
function wp_kses_post( $s ) { return $s; }
function get_option( $k, $d = false ) { return $d; }
function add_shortcode( $a, $b ) {}
function add_action( $a, $b ) {}
function sanitize_key( $s ) { return strtolower( preg_replace( '/[^a-zA-Z0-9_\-]/', '', (string) $s ) ); }
function sanitize_text_field( $s ) { return trim( (string) $s ); }
function wp_unslash( $s ) { return $s; }
function shortcode_atts( $d, $a, $n = '' ) { return array_merge( $d, (array) $a ); }
function wp_enqueue_style() {}
function wp_enqueue_script() {}
function wp_localize_script() {}
function get_permalink() { return 'https://example.org/tutorial/'; }
function add_query_arg( $k, $v, $u ) { return $u . '?' . $k . '=' . $v; }

$_GET    = &$GLOBALS['fl_get'];
$_COOKIE = &$GLOBALS['fl_cookie'];

require ( getenv( 'FL_PLUGIN' ) ?: dirname( __DIR__ ) . '/wordpress/fossedalab-tutorial' ) . '/fossedalab-tutorial.php';

$mode = $argv[1] ?? 'check';
$dir  = $argv[2] ?? '/tmp/fossedalab-plugin-snapshot';
$fail = 0;
function check( $name, $ok ) {
	global $fail;
	echo ( $ok ? 'PASS ' : 'FAIL ' ) . $name . "\n";
	if ( ! $ok ) {
		++$fail;
	}
}

function render_all() {
	$out = array();
	foreach ( fossedalab_tut_chapters() as $c ) {
		$GLOBALS['fl_get'] = array( 'fl' => $c['slug'] );
		$out[ $c['slug'] ] = fossedalab_tut_shortcode( array() );
	}
	return $out;
}

if ( 'snapshot' === $mode ) {
	@mkdir( $dir, 0777, true );
	foreach ( render_all() as $slug => $html ) {
		file_put_contents( "$dir/$slug.html", $html );
	}
	echo 'snapshot: ' . count( fossedalab_tut_chapters() ) . " chapters in $dir\n";
	exit( 0 );
}

if ( 'demo' === $mode ) {
	$dir = '/nonexistent';
}
// 1. With the default PDK, every page is exactly what it was.
$same = 0;
$all  = render_all();
foreach ( $all as $slug => $html ) {
	$ref = @file_get_contents( "$dir/$slug.html" );
	if ( false === $ref ) {
		continue;              // a chapter added since the snapshot
	}
	if ( $ref === $html ) {
		++$same;
	} else {
		check( "unchanged: $slug", false );
	}
}
if ( 'demo' !== $mode ) {
	check( "IHP pages unchanged ($same)", $same > 0 );
}
foreach ( $all as $slug => $html ) {
	if ( preg_match( '/\{\{[a-z_:.0-9-]+\}\}/', $html, $m ) ) {
		check( "no placeholder left in $slug: {$m[0]}", false );
	}
}

// 2. The PDK parts, if the plugin has them.
if ( function_exists( 'fossedalab_tut_pdks' ) ) {
	$pdks = fossedalab_tut_pdks();
	check( 'the default PDK is listed first', array_keys( $pdks )[0] === 'ihp-sg13g2' );
	$vals = fossedalab_tut_values( 'ihp-sg13g2' );
	check( 'IHP values: A0', isset( $vals['a0'] ) && '57.61' === $vals['a0'] );
	foreach ( fossedalab_tut_chapters() as $c ) {
		$raw = file_get_contents( FOSSEDALAB_TUT_DIR . 'content/' . $c['file'] );
		preg_match_all( '/\{\{v:([a-z0-9_]+)\}\}/', $raw, $m );
		foreach ( array_unique( $m[1] ) as $k ) {
			if ( ! isset( $vals[ $k ] ) ) {
				check( "{$c['file']}: value $k is in ihp-sg13g2.json", false );
			}
		}
	}
	// a PDK without its own chapter: shown with IHP, and said so
	$GLOBALS['fl_get'] = array( 'fl' => 'simulation', 'fl_pdk' => 'nosuchpdk' );
	$html              = fossedalab_tut_shortcode( array() );
	check( 'an unknown PDK falls back to the default', $html === $all['simulation'] );
	if ( count( $pdks ) > 1 ) {
		$other              = array_keys( $pdks )[1];
		$GLOBALS['fl_get'] = array( 'fl' => 'simulation', 'fl_pdk' => $other );
		$html               = fossedalab_tut_shortcode( array() );
		check( "a selector when there are several PDKs ($other)", false !== strpos( $html, 'fossedalab-pdk' ) );
	} else {
		check( 'no selector with one PDK', false === strpos( $all['simulation'], 'fossedalab-pdk' ) );
	}
}

// 2b. The memristor track: its own chapters, PDK, numbers and pictures; no selector.
if ( function_exists( 'fossedalab_tut_track_of' ) && 'demo' !== $mode ) {
	$mem = fossedalab_tut_chapters( 'memristor' );
	check( 'memristor track: 7 chapters', 7 === count( $mem ) );
	check( 'memristor chapters are not in the main track',
		! array_intersect( array_column( $mem, 'slug' ), array_keys( $all ) ) );
	check( 'memristor track: its PDK', 'openmemristorpdk' === fossedalab_tut_default_pdk( 'memristor' ) );
	$mvals = fossedalab_tut_values( 'openmemristorpdk' );
	foreach ( $mem as $c ) {
		$GLOBALS['fl_get'] = array( 'fl' => $c['slug'] );
		$html               = fossedalab_tut_shortcode( array( 'track' => 'memristor' ) );
		if ( preg_match( '/\{\{[a-z_:.0-9-]+\}\}/', $html, $m ) ) {
			check( "no placeholder left in {$c['slug']}: {$m[0]}", false );
		}
		preg_match_all( '#content/img/(mem_[a-z0-9_]+\.png)#', $html, $im );
		foreach ( $im[1] as $f ) {
			if ( ! is_file( FOSSEDALAB_TUT_DIR . "content/img/$f" ) ) {
				check( "{$c['slug']}: picture $f", false );
			}
		}
		if ( false !== strpos( $html, 'fossedalab-pdk' ) ) {
			check( "{$c['slug']}: no PDK selector in the track", false );
		}
	}
	$GLOBALS['fl_get'] = array( 'fl' => 'mem-write-read' );
	$wr                 = fossedalab_tut_shortcode( array( 'track' => 'memristor' ) );
	check( 'memristor values: the read margin', isset( $mvals['wr_margin'] ) && false !== strpos( $wr, $mvals['wr_margin'] ) );
	check( '[fossedalab_chapter slug="mem-overview"]', strlen( fossedalab_tut_chapter_shortcode( array( 'slug' => 'mem-overview' ) ) ) > 500 );
}

// 3. A copy of the plugin with a second PDK "demo" (mode "demo"): its own chapter,
//    picture and values; the other chapters shown with IHP, and said so.
if ( 'demo' === $mode ) {
	$GLOBALS['fl_get'] = array( 'fl' => 'simulation', 'fl_pdk' => 'demo' );
	$sim                = fossedalab_tut_shortcode( array() );
	check( 'demo: its own chapter', false !== strpos( $sim, 'DEMO CHAPTER a0=12.34' ) );
	check( 'demo: its own picture', false !== strpos( $sim, 'content/img/demo/lm_tour.png' ) );
	check( 'demo: the default picture when it has none', false !== strpos( $sim, 'content/img/xschem_tb_ac.png' ) );
	check( 'demo: the selector, demo chosen', false !== strpos( $sim, '<strong>Demo PDK</strong>' ) );
	check( 'demo: links keep the PDK', false !== strpos( $sim, 'fl_pdk=demo' ) );
	$GLOBALS['fl_get'] = array( 'fl' => 'overview', 'fl_pdk' => 'demo' );
	$ov                 = fossedalab_tut_shortcode( array() );
	check( 'demo: a chapter it has not: shown with IHP, and said so',
		false !== strpos( $ov, 'no Demo PDK version yet' ) && false !== strpos( $ov, 'shown with IHP SG13G2' ) );
	$GLOBALS['fl_get']    = array( 'fl' => 'simulation' );
	$GLOBALS['fl_cookie'] = array( 'fossedalab_pdk' => 'demo' );
	check( 'demo: the reader\'s last choice (cookie)', false !== strpos( fossedalab_tut_shortcode( array() ), 'DEMO CHAPTER' ) );
	$GLOBALS['fl_cookie'] = array();
	check( 'demo: a page fixed to IHP (pdk="ihp-sg13g2") has no selector',
		false === strpos( fossedalab_tut_shortcode( array( 'pdk' => 'ihp-sg13g2' ) ), 'fossedalab-pdk' ) );
	check( '[fossedalab_chapter pdk="demo"]', false !== strpos( fossedalab_tut_chapter_shortcode( array( 'slug' => 'simulation', 'pdk' => 'demo' ) ), 'DEMO CHAPTER' ) );
}

echo ( $fail ? 'FAILED' : 'ALL PASS' ) . ": $fail failures\n";
exit( $fail ? 1 : 0 );
