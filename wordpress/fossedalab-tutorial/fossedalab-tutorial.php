<?php
/**
 * Plugin Name:       FOSSEDAlab Tutorial
 * Plugin URI:        https://memristors.uib.es/index.php/education/fosslab/
 * Description:       The analog design flow with free tools and the IHP SG13G2 open PDK: an op-amp from schematic to post-layout simulation. Insert with [fossedalab_tutorial] (all chapters, with navigation) or [fossedalab_chapter slug="..."].
 * Version:           0.2.0
 * Requires at least: 5.8
 * Requires PHP:      7.4
 * Author:            R. Picos (Universitat de les Illes Balears)
 * License:           Apache-2.0
 * Text Domain:       fossedalab-tutorial
 */

if ( ! defined( 'ABSPATH' ) ) {
	exit;
}

define( 'FOSSEDALAB_TUT_VERSION', '0.2.0' );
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

function fossedalab_tut_render_chapter_body( $chapter ) {
	$file = FOSSEDALAB_TUT_DIR . 'content/' . basename( $chapter['file'] );
	if ( ! is_readable( $file ) ) {
		return '<p>' . esc_html__( 'Chapter not found.', 'fossedalab-tutorial' ) . '</p>';
	}
	$html = file_get_contents( $file );
	foreach ( fossedalab_tut_vars() as $k => $v ) {
		$html = str_replace( '{{' . $k . '}}', esc_html( $v ), $html );
	}
	$html = str_replace( '{{img}}', esc_url( FOSSEDALAB_TUT_URL . 'content/img' ), $html );
	return wp_kses_post( $html );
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
	return esc_url( add_query_arg( 'fl', $slug, get_permalink() ) . '#fossedalab' );
}

/**
 * [fossedalab_tutorial start="overview"]
 * The whole tutorial on one page: chapter list, the selected chapter, and
 * previous/next links. The chapter is chosen with ?fl=<slug>.
 */
function fossedalab_tut_shortcode( $atts ) {
	$atts     = shortcode_atts( array( 'start' => '' ), $atts, 'fossedalab_tutorial' );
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

	$out  = '<div id="fossedalab" class="fossedalab">';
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
	$out .= fossedalab_tut_render_chapter_body( $cur );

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
	$atts = shortcode_atts( array( 'slug' => '' ), $atts, 'fossedalab_chapter' );
	list( , $c ) = fossedalab_tut_find( sanitize_key( $atts['slug'] ) );
	if ( ! $c ) {
		return '';
	}
	fossedalab_tut_enqueue();
	return '<div class="fossedalab"><article class="fossedalab-chapter">' . fossedalab_tut_render_chapter_body( $c ) . '</article></div>';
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
