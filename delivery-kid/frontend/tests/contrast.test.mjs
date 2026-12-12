/**
 * Every pair of text and ground in style.css, by day and by night, at 4.5:1
 * or better (WCAG AA for text of ordinary size).
 *
 * The colours are read out of the stylesheet itself, so a change to one of
 * them is checked without anyone remembering to. The pairs are the ones the
 * stylesheet uses: which custom property is drawn over which.
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

const css = readFileSync( new URL( '../app/style.css', import.meta.url ), 'utf8' );

/** The custom properties a block of CSS sets: {name: '#rrggbb'}. */
function properties( block ) {
	return Object.fromEntries( [ ...block.matchAll( /--([a-z-]+):\s*(#[0-9a-fA-F]{6})\b/g ) ].map( ( m ) => [ m[ 1 ], m[ 2 ] ] ) );
}

const night = properties( /:root\s*\{([^}]*)\}/.exec( css )[ 1 ] );
const day = { ...night, ...properties( /prefers-color-scheme:\s*light\)\s*\{\s*:root\s*\{([^}]*)\}/.exec( css )[ 1 ] ) };

function luminance( hex ) {
	const [ r, g, b ] = [ 1, 3, 5 ].map( ( i ) => parseInt( hex.slice( i, i + 2 ), 16 ) / 255 )
		.map( ( c ) => ( c <= 0.03928 ? c / 12.92 : ( ( c + 0.055 ) / 1.055 ) ** 2.4 ) );
	return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

export function contrast( a, b ) {
	const [ hi, lo ] = [ luminance( a ), luminance( b ) ].sort( ( x, y ) => y - x );
	return ( hi + 0.05 ) / ( lo + 0.05 );
}

/** [text, ground]: each is a custom property's name. */
const PAIRS = [
	[ 'ink', 'ground' ], [ 'ink', 'raised' ],
	[ 'dim', 'ground' ], [ 'dim', 'raised' ],
	[ 'tomato', 'ground' ], [ 'tomato', 'raised' ],
	[ 'on-tomato', 'tomato-ground' ],
	[ 'on-carrot', 'carrot' ],
	[ 'ground', 'ink' ],          // the chosen shelf, the chosen quality: the page's ground as text on its ink
	[ 'warn', 'raised' ],
];

for ( const [ name, colours ] of [ [ 'by night', night ], [ 'by day', day ] ] ) {
	test( `text reads against its ground ${ name }`, () => {
		for ( const [ text, ground ] of PAIRS ) {
			assert.ok( colours[ text ] && colours[ ground ], `--${ text } and --${ ground } are both set ${ name }` );
			const ratio = contrast( colours[ text ], colours[ ground ] );
			assert.ok( ratio >= 4.5, `--${ text } (${ colours[ text ] }) on --${ ground } (${ colours[ ground ] }) is ${ ratio.toFixed( 2 ) }:1 ${ name }` );
		}
	} );
}

test( 'the colours written straight into a rule read too', () => {
	// The tiles and the player's own panels are dark whatever the hour, so their colours are written out.
	// The first pair is a badge at its worst: white on 78% black over a picture that is pure white.
	for ( const [ text, ground ] of [ [ '#ffffff', '#383838' ], [ '#d8d5cf', '#2a2a30' ], [ '#ffd166', '#17171a' ], [ '#f3f1ec', '#17171a' ], [ '#ff8f78', '#17171a' ], [ '#17171a', '#f3f1ec' ] ] ) {
		assert.ok( contrast( text, ground ) >= 4.5, `${ text } on ${ ground } is ${ contrast( text, ground ).toFixed( 2 ) }:1` );
	}
} );
