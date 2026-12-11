/**
 * How the player decides to play a stream, without a browser.
 *
 * The decision that cost a week: an iPhone has ManagedMediaSource and no
 * MediaSource, hls.js says it is supported there, and what it plays is
 * sound over a black picture (Skyler's iPhone 17, 8 and 9 Nov 2026;
 * magenta#438). So hls.js is used only where there is a classic
 * MediaSource, and Safari plays the stream itself everywhere else.
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { hlsPath, levelLabel } from '../app/player.js';

const Hls = { isSupported: () => true };
const hlsOnly = ( type ) => type === 'application/vnd.apple.mpegurl';

test( 'a desktop browser with MediaSource is driven by hls.js', () => {
	assert.equal( hlsPath( { Hls, MediaSource: function () {} }, () => false ), 'hls.js' );
	// Chrome says "maybe" to native HLS too; hls.js still drives, so the ladder can be offered.
	assert.equal( hlsPath( { Hls, MediaSource: function () {} }, hlsOnly ), 'hls.js' );
} );

test( 'an iPhone, with only ManagedMediaSource, plays the stream itself', () => {
	assert.equal( hlsPath( { Hls, ManagedMediaSource: function () {} }, hlsOnly ), 'native' );
} );

test( 'where hls.js did not load, or says it cannot, Safari\'s own or the plain file', () => {
	assert.equal( hlsPath( { MediaSource: function () {} }, hlsOnly ), 'native' );
	assert.equal( hlsPath( { Hls: { isSupported: () => false }, MediaSource: function () {} }, () => false ), 'direct' );
	assert.equal( hlsPath( {}, () => false ), 'direct' );
} );

test( 'a rendition is named by the short side of its picture', () => {
	assert.equal( levelLabel( { width: 1920, height: 1080 } ), '1080p' );
	assert.equal( levelLabel( { width: 720, height: 1280 } ), '720p', 'a phone held upright' );
	assert.equal( levelLabel( { width: 0, height: 0 } ), 'Audio only' );
	assert.equal( levelLabel( {} ), 'Audio only' );
} );
