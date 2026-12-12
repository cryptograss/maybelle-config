/**
 * The front end and the box that serves it, held to each other.
 *
 * The page is plain files; what serves them is a Caddy site written in the
 * playbook, with a Content-Security-Policy that names the only hosts the
 * page may talk to. Each of these would be found on the day of a deploy
 * otherwise, as a blank page: a host the script names and the policy
 * doesn't, a file the page asks for that Caddy doesn't hand out, an inline
 * script the policy refuses.
 */
import assert from 'node:assert/strict';
import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { test } from 'node:test';

import { GATEWAY, RABBITHOLE, WIKI } from '../app/config.js';

const here = new URL( '..', import.meta.url );
const read = ( path ) => readFileSync( new URL( path, here ), 'utf8' );
const playbook = read( '../ansible/playbook.yml' );
const html = read( 'index.html' );

function playbookVar( name ) {
	const found = new RegExp( `^\\s+${ name }:\\s*"([^"]+)"`, 'm' ).exec( playbook );
	assert.ok( found, `the playbook sets ${ name }` );
	return found[ 1 ];
}

/** The Caddy site's `handle @frontend { … }`, with the playbook's own variables filled in. */
function site() {
	const paths = /@frontend path ([^\n]+)/.exec( playbook )[ 1 ].trim().split( /\s+/ );
	const policy = /Content-Security-Policy "([^"]+)"/.exec( playbook )[ 1 ]
		.replaceAll( '{{ ipfs_gateway_domain }}', playbookVar( 'ipfs_gateway_domain' ) )
		.replaceAll( '{{ frontend_wiki }}', playbookVar( 'frontend_wiki' ) );
	assert.ok( ! policy.includes( '{{' ), 'every variable in the policy is one this test knows: ' + policy );
	const directives = Object.fromEntries( policy.split( ';' ).map( ( d ) => d.trim().split( /\s+/ ) ).map( ( [ name, ...values ] ) => [ name, values ] ) );
	return { paths, directives };
}

/** Does Caddy's path matcher hand this path to the front end? */
function served( path, paths ) {
	return paths.some( ( p ) => ( p.endsWith( '/*' ) ? path.startsWith( p.slice( 0, -1 ) ) : path === p ) );
}

test( 'the script and the playbook name the same wiki and the same gateway', () => {
	assert.equal( GATEWAY, 'https://' + playbookVar( 'ipfs_gateway_domain' ) );
	assert.equal( WIKI, playbookVar( 'frontend_wiki' ) );
	assert.ok( RABBITHOLE.startsWith( WIKI + '/' ) );
} );

test( 'the policy lets the page reach the wiki and the gateway, and nothing it names beyond them', () => {
	const { directives } = site();
	assert.deepEqual( directives[ 'default-src' ], [ "'none'" ] );
	assert.deepEqual( directives[ 'script-src' ], [ "'self'" ], 'no script but the site\'s own: no inline, no eval, no CDN' );
	assert.deepEqual( directives[ 'style-src' ], [ "'self'" ] );
	for ( const [ directive, host ] of [
		[ 'connect-src', WIKI ], [ 'connect-src', GATEWAY ],   // the catalog; streams and sound files
		[ 'img-src', WIKI ], [ 'img-src', GATEWAY ],           // covers and Blue Railroad stills; posters
		[ 'media-src', GATEWAY ],                              // a plain video, a song
	] ) {
		assert.ok( directives[ directive ].includes( host ), `${ directive } allows ${ host }` );
	}
	// hls.js assembles the stream into a blob and runs its worker from one; captions are a blob too.
	assert.ok( directives[ 'media-src' ].includes( 'blob:' ) );
	assert.ok( directives[ 'worker-src' ].includes( 'blob:' ) );
	const hosts = new Set( Object.values( directives ).flat().filter( ( v ) => v.startsWith( 'http' ) ) );
	assert.deepEqual( [ ...hosts ].sort(), [ GATEWAY, WIKI ].sort() );
} );

test( 'every file the page asks for is there, and is one Caddy hands out', () => {
	const { paths } = site();
	const asked = [ ...html.matchAll( /(?:src|href)="(\/[^"]*)"/g ) ].map( ( m ) => m[ 1 ] );
	assert.ok( asked.includes( '/app/main.js' ) && asked.includes( '/app/style.css' ) && asked.includes( '/vendor/js-yaml.min.js' ) );
	for ( const path of asked.concat( [ '/vendor/hls.min.js', '/index.html' ] ) ) {
		assert.ok( served( path, paths ), `Caddy's matcher takes ${ path }` );
		assert.ok( path === '/' || existsSync( new URL( '.' + path, here ) ), `${ path } is in the repository` );
	}
	assert.ok( served( '/', paths ) );
	// What stays the pinning service's, or gets the plain line it always did.
	for ( const path of [ '/health', '/draft-content/init', '/torrent/x.torrent', '/tests/catalog.test.mjs', '/serve.py' ] ) {
		assert.ok( ! served( path, paths ), `${ path } is not the front end's` );
	}
} );

test( 'each module imports only its neighbours', () => {
	const modules = readdirSync( new URL( 'app/', here ) ).filter( ( f ) => f.endsWith( '.js' ) );
	assert.ok( modules.length >= 5 );
	for ( const file of modules ) {
		for ( const [ , from ] of read( 'app/' + file ).matchAll( /^import[^'"]*['"]([^'"]+)['"]/gm ) ) {
			assert.ok( from.startsWith( './' ), `${ file } imports ${ from }: a bare name would ask a CDN or a bundler this site doesn't have` );
			assert.ok( existsSync( new URL( 'app/' + from.slice( 2 ), here ) ), `${ file } imports ${ from }, which exists` );
		}
	}
} );

test( 'nothing on the page is inline, since the policy would refuse it', () => {
	assert.ok( ! /<script(?![^>]*\bsrc=)[^>]*>/.test( html ), 'no inline script' );
	assert.ok( ! /<style\b/.test( html ), 'no inline stylesheet' );
	assert.ok( ! /\sstyle="/.test( html ), 'no style attribute' );
	assert.ok( ! /\son[a-z]+="/.test( html ), 'no inline handler' );
	for ( const file of readdirSync( new URL( 'app/', here ) ).filter( ( f ) => f.endsWith( '.js' ) ) ) {
		const source = read( 'app/' + file );
		assert.ok( ! /\.innerHTML\s*=|insertAdjacentHTML|document\.write/.test( source ), `${ file } builds the page from nodes, not from HTML in a string` );
		assert.ok( ! /\bstyle\s*[:=]\s*['"`]|setAttribute\(\s*['"]style/.test( source ), `${ file } sets no style attribute` );
	}
} );

test( 'every link on the page that leaves it goes to the wiki', () => {
	const away = [ ...html.matchAll( /href="(https?:[^"]+)"/g ) ].map( ( m ) => m[ 1 ] );
	assert.ok( away.length >= 4 );
	for ( const href of away ) {
		assert.ok( href.startsWith( WIKI + '/' ), href );
	}
} );

test( 'the vendored libraries are the releases they say they are', async () => {
	const { createHash } = await import( 'node:crypto' );
	const sri = ( path ) => 'sha384-' + createHash( 'sha384' ).update( readFileSync( new URL( path, here ) ) ).digest( 'base64' );
	// hls.js 1.7.3, dist/hls.min.js: the hash PickiPedia's own player pins it by (ext.pickipediaReleases.videoPlayer.js).
	assert.equal( sri( 'vendor/hls.min.js' ), 'sha384-cciJ0zi8d1uMKC2zJd7jvPY4HQt7W4ByUI/FlMkltvBi31aW61rcpVBhpmW8/NwX' );
	// js-yaml 4.1.1, dist/js-yaml.min.js, from its npm tarball.
	assert.equal( sri( 'vendor/js-yaml.min.js' ), 'sha384-ZeqCzuWczURac3RacSufGD7oSbzeaX7xxnnOr3PTcYTLx4Av0qBj0kBq7AeCtHLA' );
} );
