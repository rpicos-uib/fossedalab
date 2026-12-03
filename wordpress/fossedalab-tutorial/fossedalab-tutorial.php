<?php
/**
 * Plugin Name:       FOSSEDAlab Tutorial
 * Plugin URI:        https://memristors.uib.es/index.php/education/fosslab/
 * Description:       The analog design flow with free tools and the IHP SG13G2 or SkyWater SKY130 open PDK: an op-amp from schematic to post-layout simulation. Insert with [fossedalab_tutorial] (all chapters, with navigation) or [fossedalab_chapter slug="..."].
 * Version:           0.4.1
 * Requires at least: 5.8
 * Requires PHP:      7.4
 * Author:            R. Picos (Universitat de les Illes Balears)
 * License:           Apache-2.0
 * Text Domain:       fossedalab-tutorial
 */

if ( ! defined( 'ABSPATH' ) ) {
	exit;
}

define( 'FOSSEDALAB_TUT_VERSION', '0.4.1' );
define( 'FOSSEDALAB_TUT_DIR', plugin_dir_path( __FILE__ ) );
define( 'FOSSEDALAB_TUT_URL', plugin_dir_url( __FILE__ ) );

/** Chapters, in order, from content/chapters.json. */
function fossedalab_tut_chapters() {
	static $chapters = null;
	if ( null === $chapters ) {
		$json     = file_get_contents( FOSSEDALAB_TUT_DIR . 'content/chapters.json' );
		$data     = json_decode( $json, true );
		$chapters = is_array( $data ) ? $data : array();
	}
	return $chapters;
}

function fossedalab_tut_find( $slug ) {
	foreach ( fossedalab_tut_chapters() as $i => $c ) {
		if ( $c['slug'] === $slug ) {
			return array( $i, $c );
		}
	}
	return array( -1, null );
}

/**
 * Chapter numbers, as the chapters' texts use them: the first chapter is 0;
 * a chapter with "parent": "<slug>" in chapters.json is a part of that
 * chapter, numbered 13.1, 13.2... and listed under it.
 */
function fossedalab_tut_numbers() {
	static $numbers = null;
	if ( null === $numbers ) {
		$numbers = array();
		$top     = -1;
		$sub     = array();
		$of      = array();
		foreach ( fossedalab_tut_chapters() as $i => $c ) {
			if ( empty( $c['parent'] ) ) {
				++$top;
				$of[ $c['slug'] ] = $top;
				$numbers[ $i ]    = (string) $top;
			} else {
				$p             = $c['parent'];
				$sub[ $p ]     = isset( $sub[ $p ] ) ? $sub[ $p ] + 1 : 1;
				$numbers[ $i ] = ( isset( $of[ $p ] ) ? $of[ $p ] : '?' ) . '.' . $sub[ $p ];
			}
		}
	}
	return $numbers;
}

/** The slug of the chapter a page belongs to (itself, or its parent). */
function fossedalab_tut_group( $c ) {
	return empty( $c['parent'] ) ? $c['slug'] : $c['parent'];
}

/** Settings used inside the chapters as {{name}}. */
function fossedalab_tut_vars() {
	// the settings saved by the plugin under its old name (FOSSLab Tutorial), until saved again
	$o = get_option( 'fossedalab_tut_options', get_option( 'fosslab_tut_options', array() ) );
	return array(
		'server'  => isset( $o['server'] ) && $o['server'] ? $o['server'] : 'eda.example.edu',
		'prefix'  => isset( $o['prefix'] ) && $o['prefix'] ? $o['prefix'] : '/opt/fossedalab',
		'course'  => isset( $o['course'] ) && $o['course'] ? $o['course'] : 'Microelectronics',
		'contact' => isset( $o['contact'] ) ? $o['contact'] : '',
	);
}

/* --- PDKs: the same tutorial with another PDK's pictures and values ---------------
 *
 * content/pdks.json        the tutorial's PDKs, the default first:
 *                          [{"pdk": "ihp-sg13g2", "title": "IHP SG13G2"},
 *                           {"pdk": "sky130A", "title": "SkyWater SKY130", "chapters": ["simulation", ...]}]
 * content/values/<pdk>.json  {"a0": "57.61", ...}: {{v:a0}} in the chapters (written by fossedalab shots)
 * content/pdk/<pdk>/<file>   that PDK's own version of a chapter (else the default's, with a note)
 * content/img/<pdk>/<image>  that PDK's picture (else the default's)
 */

function fossedalab_tut_pdks() {
	static $pdks = null;
	if ( null === $pdks ) {
		$pdks = array();
		$data = json_decode( (string) @file_get_contents( FOSSEDALAB_TUT_DIR . 'content/pdks.json' ), true );
		foreach ( is_array( $data ) ? $data : array() as $p ) {
			if ( ! empty( $p['pdk'] ) ) {
				$pdks[ $p['pdk'] ] = $p;
			}
		}
		if ( ! $pdks ) {
			$pdks = array( 'ihp-sg13g2' => array( 'pdk' => 'ihp-sg13g2', 'title' => 'IHP SG13G2' ) );
		}
	}
	return $pdks;
}

function fossedalab_tut_default_pdk() {
	return array_keys( fossedalab_tut_pdks() )[0];
}

/** The PDK to show: the link's choice, then the reader's last one (cookie), then the page's. */
function fossedalab_tut_current_pdk( $fixed = '' ) {
	$pdks = fossedalab_tut_pdks();
	$want = '';
	if ( $fixed ) {
		$want = $fixed;
	} elseif ( isset( $_GET['fl_pdk'] ) ) { // phpcs:ignore WordPress.Security.NonceVerification
		$want = sanitize_text_field( wp_unslash( $_GET['fl_pdk'] ) ); // phpcs:ignore WordPress.Security.NonceVerification
	} elseif ( isset( $_COOKIE['fossedalab_pdk'] ) ) {
		$want = sanitize_text_field( wp_unslash( $_COOKIE['fossedalab_pdk'] ) );
	}
	return isset( $pdks[ $want ] ) ? $want : fossedalab_tut_default_pdk();
}

/** The values {{v:key}} for a PDK: its own, over the default PDK's. */
function fossedalab_tut_values( $pdk ) {
	static $cache = array();
	if ( ! isset( $cache[ $pdk ] ) ) {
		$read = function ( $p ) {
			$file = FOSSEDALAB_TUT_DIR . 'content/values/' . basename( $p ) . '.json';
			$data = is_readable( $file ) ? json_decode( (string) file_get_contents( $file ), true ) : null;
			return is_array( $data ) ? $data : array();
		};
		$cache[ $pdk ] = array_merge( $read( fossedalab_tut_default_pdk() ), $read( $pdk ) );
	}
	return $cache[ $pdk ];
}

function fossedalab_tut_render_chapter_body( $chapter, $pdk = '' ) {
	$pdk     = $pdk ? $pdk : fossedalab_tut_default_pdk();
	$default = fossedalab_tut_default_pdk();
	$name    = basename( $chapter['file'] );
	$own     = FOSSEDALAB_TUT_DIR . 'content/pdk/' . basename( $pdk ) . '/' . $name;
	$file    = ( $pdk !== $default && is_readable( $own ) ) ? $own : FOSSEDALAB_TUT_DIR . 'content/' . $name;
	if ( ! is_readable( $file ) ) {
		return '<p>' . esc_html__( 'Chapter not found.', 'fossedalab-tutorial' ) . '</p>';
	}
	$html = file_get_contents( $file );
	foreach ( fossedalab_tut_vars() as $k => $v ) {
		$html = str_replace( '{{' . $k . '}}', esc_html( $v ), $html );
	}
	$values = fossedalab_tut_values( $pdk );
	$html   = preg_replace_callback(
		'/\{\{v:([a-z0-9_]+)\}\}/',
		function ( $m ) use ( $values ) {
			return isset( $values[ $m[1] ] ) ? esc_html( $values[ $m[1] ] ) : '?';
		},
		$html
	);
	$img  = FOSSEDALAB_TUT_URL . 'content/img';
	$html = preg_replace_callback(
		'/\{\{img\}\}\/([A-Za-z0-9_.-]+)/',
		function ( $m ) use ( $img, $pdk, $default ) {
			if ( $pdk !== $default && is_readable( FOSSEDALAB_TUT_DIR . 'content/img/' . basename( $pdk ) . '/' . $m[1] ) ) {
				return esc_url( $img . '/' . $pdk . '/' . $m[1] );
			}
			return esc_url( $img . '/' . $m[1] );
		},
		$html
	);
	$html = str_replace( '{{img}}', esc_url( $img ), $html );
	if ( $pdk !== $default && ! is_readable( $own ) ) {
		$pdks = fossedalab_tut_pdks();
		$covers = isset( $pdks[ $pdk ]['chapters'] ) ? (array) $pdks[ $pdk ]['chapters'] : array();
		if ( ! in_array( $chapter['slug'], $covers, true ) ) {
			$html = '<p class="fossedalab-draft">' . esc_html(
				sprintf(
					/* translators: 1: the chosen PDK, 2: the PDK the chapter is shown with */
					__( 'This chapter has no %1$s version yet: it is shown with %2$s.', 'fossedalab-tutorial' ),
					$pdks[ $pdk ]['title'],
					$pdks[ $default ]['title']
				)
			) . '</p>' . $html;
		}
	}
	return wp_kses_post( $html );
}

/** PDK: [IHP SG13G2] SKY130 ...: only when the tutorial has more than one. */
function fossedalab_tut_pdk_selector( $pdk, $slug ) {
	$pdks = fossedalab_tut_pdks();
	if ( count( $pdks ) < 2 ) {
		return '';
	}
	$out = '<p class="fossedalab-pdk">' . esc_html__( 'PDK:', 'fossedalab-tutorial' );
	foreach ( $pdks as $k => $p ) {
		$url  = add_query_arg( 'fl_pdk', $k, add_query_arg( 'fl', $slug, get_permalink() ) ) . '#fossedalab';
		$out .= $k === $pdk
			? ' <strong>' . esc_html( $p['title'] ) . '</strong>'
			: ' <a href="' . esc_url( $url ) . '" data-pdk="' . esc_attr( $k ) . '">' . esc_html( $p['title'] ) . '</a>';
	}
	return $out . '</p>';
}

function fossedalab_tut_enqueue() {
	wp_enqueue_style( 'fossedalab-tutorial', FOSSEDALAB_TUT_URL . 'assets/fossedalab.css', array(), FOSSEDALAB_TUT_VERSION );
	wp_enqueue_script( 'fossedalab-tutorial', FOSSEDALAB_TUT_URL . 'assets/fossedalab.js', array(), FOSSEDALAB_TUT_VERSION, true );
	wp_localize_script(
		'fossedalab-tutorial',
		'fossedalabTut',
		array(
			'copy'   => __( 'Copy', 'fossedalab-tutorial' ),
			'copied' => __( 'Copied', 'fossedalab-tutorial' ),
		)
	);
}

/** Link to a chapter on the current page (?fl=slug). */
function fossedalab_tut_link( $slug ) {
	$url = add_query_arg( 'fl', $slug, get_permalink() );
	$pdk = $GLOBALS['fossedalab_tut_pdk'] ?? '';
	if ( $pdk && fossedalab_tut_default_pdk() !== $pdk ) {
		$url = add_query_arg( 'fl_pdk', $pdk, $url );
	}
	return esc_url( $url . '#fossedalab' );
}

/**
 * [fossedalab_tutorial start="overview"]
 * The whole tutorial on one page: chapter list, the selected chapter, and
 * previous/next links. The chapter is chosen with ?fl=<slug>.
 */
function fossedalab_tut_shortcode( $atts ) {
	$atts     = shortcode_atts( array( 'start' => '', 'pdk' => '' ), $atts, 'fossedalab_tutorial' );
	$chapters = fossedalab_tut_chapters();
	if ( ! $chapters ) {
		return '';
	}
	fossedalab_tut_enqueue();
	$slug = isset( $_GET['fl'] ) ? sanitize_key( wp_unslash( $_GET['fl'] ) ) : sanitize_key( $atts['start'] ); // phpcs:ignore WordPress.Security.NonceVerification
	list( $idx, $cur ) = fossedalab_tut_find( $slug );
	if ( ! $cur ) {
		$idx = 0;
		$cur = $chapters[0];
	}

	$pdk                          = fossedalab_tut_current_pdk( sanitize_text_field( $atts['pdk'] ) );
	$GLOBALS['fossedalab_tut_pdk'] = $pdk;
	$out  = '<div id="fossedalab" class="fossedalab">';
	if ( ! $atts['pdk'] ) {
		$out .= fossedalab_tut_pdk_selector( $pdk, $cur['slug'] );
	}
	$nums  = fossedalab_tut_numbers();
	$group = fossedalab_tut_group( $cur );
	$out  .= '<nav class="fossedalab-toc" aria-label="' . esc_attr__( 'Tutorial chapters', 'fossedalab-tutorial' ) . '"><ol>';
	$open  = false;            // inside a nested list of parts
	foreach ( $chapters as $i => $c ) {
		$is_sub = ! empty( $c['parent'] );
		if ( $is_sub && $c['parent'] !== $group ) {
			continue;          // the parts of the other chapters stay folded
		}
		if ( $is_sub && ! $open ) {
			$out .= '<ol class="fossedalab-parts">';
			$open = true;
		} elseif ( ! $is_sub ) {
			$out .= $open ? '</ol></li>' : ( $i > 0 ? '</li>' : '' );
			$open = false;
		}
		$cls  = $i === $idx ? ' class="current"' : '';
		$tag  = ! empty( $c['draft'] ) ? ' <span class="fossedalab-badge">' . esc_html__( 'in preparation', 'fossedalab-tutorial' ) . '</span>' : '';
		$num  = '<span class="fossedalab-num">' . esc_html( $nums[ $i ] ) . '</span> ';
		$out .= '<li' . $cls . '><a href="' . fossedalab_tut_link( $c['slug'] ) . '">' . $num . esc_html( $c['title'] ) . '</a>' . $tag;
		if ( $is_sub ) {
			$out .= '</li>';
		}
	}
	$out .= ( $open ? '</ol></li>' : '</li>' ) . '</ol></nav>';

	$out .= '<article class="fossedalab-chapter">';
	$out .= '<p class="fossedalab-kicker">' . esc_html( sprintf( __( 'Chapter %s', 'fossedalab-tutorial' ), $nums[ $idx ] ) );
	if ( ! empty( $cur['minutes'] ) ) {
		$out .= ' · ' . esc_html( sprintf( __( 'about %d min', 'fossedalab-tutorial' ), $cur['minutes'] ) );
	}
	$out .= '</p><h2 class="fossedalab-title">' . esc_html( $cur['title'] ) . '</h2>';
	if ( ! empty( $cur['draft'] ) ) {
		$out .= '<p class="fossedalab-draft">' . esc_html__( 'This chapter is in preparation: the outline is final, the worked example with real IHP SG13G2 results is being added.', 'fossedalab-tutorial' ) . '</p>';
	}
	$out .= fossedalab_tut_render_chapter_body( $cur, $pdk );

	// a chapter with parts: their list at the end
	$parts = array();
	foreach ( $chapters as $i => $c ) {
		if ( ! empty( $c['parent'] ) && $c['parent'] === $cur['slug'] ) {
			$parts[] = '<li><a href="' . fossedalab_tut_link( $c['slug'] ) . '">' . esc_html( $nums[ $i ] . ' ' . $c['title'] ) . '</a>'
				. ( ! empty( $c['minutes'] ) ? ' <span class="fossedalab-min">' . esc_html( sprintf( __( '%d min', 'fossedalab-tutorial' ), $c['minutes'] ) ) . '</span>' : '' ) . '</li>';
		}
	}
	if ( $parts ) {
		$out .= '<div class="fossedalab-parts-list"><h3>' . esc_html__( 'In this chapter', 'fossedalab-tutorial' ) . '</h3><ol>' . implode( '', $parts ) . '</ol></div>';
	}

	$out .= '<nav class="fossedalab-pager">';
	if ( $idx > 0 ) {
		$p    = $chapters[ $idx - 1 ];
		$out .= '<a class="prev" href="' . fossedalab_tut_link( $p['slug'] ) . '">← ' . esc_html( $nums[ $idx - 1 ] . ' ' . $p['title'] ) . '</a>';
	}
	if ( $idx < count( $chapters ) - 1 ) {
		$n    = $chapters[ $idx + 1 ];
		$out .= '<a class="next" href="' . fossedalab_tut_link( $n['slug'] ) . '">' . esc_html( $nums[ $idx + 1 ] . ' ' . $n['title'] ) . ' →</a>';
	}
	$out .= '</nav></article></div>';
	return $out;
}
add_shortcode( 'fossedalab_tutorial', 'fossedalab_tut_shortcode' );
add_shortcode( 'fosslab_tutorial', 'fossedalab_tut_shortcode' );       // pages written before the rename

/** [fossedalab_chapter slug="getting-started"]: one chapter, without navigation. */
function fossedalab_tut_chapter_shortcode( $atts ) {
	$atts = shortcode_atts( array( 'slug' => '', 'pdk' => '' ), $atts, 'fossedalab_chapter' );
	list( , $c ) = fossedalab_tut_find( sanitize_key( $atts['slug'] ) );
	if ( ! $c ) {
		return '';
	}
	fossedalab_tut_enqueue();
	$pdk = fossedalab_tut_current_pdk( sanitize_text_field( $atts['pdk'] ) );
	return '<div class="fossedalab"><article class="fossedalab-chapter">' . fossedalab_tut_render_chapter_body( $c, $pdk ) . '</article></div>';
}
add_shortcode( 'fossedalab_chapter', 'fossedalab_tut_chapter_shortcode' );
add_shortcode( 'fosslab_chapter', 'fossedalab_tut_chapter_shortcode' );

/* --- Settings > FOSSEDAlab Tutorial -------------------------------------------- */

function fossedalab_tut_admin_menu() {
	add_options_page( 'FOSSEDAlab Tutorial', 'FOSSEDAlab Tutorial', 'manage_options', 'fossedalab-tutorial', 'fossedalab_tut_settings_page' );
}
add_action( 'admin_menu', 'fossedalab_tut_admin_menu' );

function fossedalab_tut_register_settings() {
	register_setting(
		'fossedalab_tut',
		'fossedalab_tut_options',
		array(
			'type'              => 'array',
			'sanitize_callback' => 'fossedalab_tut_sanitize',
			'default'           => array(),
		)
	);
}
add_action( 'admin_init', 'fossedalab_tut_register_settings' );

function fossedalab_tut_sanitize( $in ) {
	$out = array();
	foreach ( array( 'server', 'prefix', 'course', 'contact' ) as $k ) {
		$out[ $k ] = isset( $in[ $k ] ) ? sanitize_text_field( $in[ $k ] ) : '';
	}
	return $out;
}

function fossedalab_tut_settings_page() {
	if ( ! current_user_can( 'manage_options' ) ) {
		return;
	}
	$v      = fossedalab_tut_vars();
	$fields = array(
		'server'  => __( 'Server students log into (host name)', 'fossedalab-tutorial' ),
		'prefix'  => __( 'FOSSEDAlab install folder on the server', 'fossedalab-tutorial' ),
		'course'  => __( 'Course name', 'fossedalab-tutorial' ),
		'contact' => __( 'Contact for problems (shown in Getting started)', 'fossedalab-tutorial' ),
	);
	echo '<div class="wrap"><h1>FOSSEDAlab Tutorial</h1>';
	echo '<p>' . esc_html__( 'Insert the tutorial in any page with the shortcode', 'fossedalab-tutorial' ) . ' <code>[fossedalab_tutorial]</code>. ';
	echo esc_html__( 'One chapter alone:', 'fossedalab-tutorial' ) . ' <code>[fossedalab_chapter slug="getting-started"]</code>.</p>';
	echo '<form method="post" action="options.php">';
	settings_fields( 'fossedalab_tut' );
	echo '<table class="form-table">';
	foreach ( $fields as $k => $label ) {
		echo '<tr><th scope="row"><label for="fl_' . esc_attr( $k ) . '">' . esc_html( $label ) . '</label></th>';
		echo '<td><input class="regular-text" id="fl_' . esc_attr( $k ) . '" name="fossedalab_tut_options[' . esc_attr( $k ) . ']" value="' . esc_attr( $v[ $k ] ) . '"></td></tr>';
	}
	echo '</table>';
	submit_button();
	echo '</form><h2>' . esc_html__( 'Chapters', 'fossedalab-tutorial' ) . '</h2><table class="widefat striped"><tbody>';
	$nums = fossedalab_tut_numbers();
	foreach ( fossedalab_tut_chapters() as $i => $c ) {
		echo '<tr><td>' . esc_html( $nums[ $i ] ) . '</td><td><code>' . esc_html( $c['slug'] ) . '</code></td><td>' . esc_html( $c['title'] ) . ( ! empty( $c['draft'] ) ? ' <em>(' . esc_html__( 'in preparation', 'fossedalab-tutorial' ) . ')</em>' : '' ) . '</td></tr>';
	}
	echo '</tbody></table></div>';
}
