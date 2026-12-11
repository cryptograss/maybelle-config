/**
 * The video player: a release's stream, its quality, its speed, its captions.
 *
 * It plays what PickiPedia's Release pages play, the way they play it
 * (pickipedia, ext.pickipediaReleases.videoPlayer.js), with one rule taken
 * from magenta's: hls.js drives the stream only where the browser has a
 * classic MediaSource. An iPhone has ManagedMediaSource instead, hls.js
 * calls that supported, and the result is sound over a black picture
 * (Skyler's iPhone 17, 8 and 9 Nov 2026). There, Safari's own HLS plays it.
 *
 * A video delivery-kid encoded is a folder under its CID: master.m3u8, a
 * ladder in AV1 and Opus, an audio-only stream, poster.jpg. An older one is
 * the file itself. Nothing on the Release page says which for certain, so
 * the stream is tried first and the plain file second.
 */

import { pinned } from './catalog.js';
import { h, keep, kept } from './dom.js';
import { captionsOf } from './wiki.js';

/* global Hls */

const SPEEDS = [ 0.5, 0.75, 1, 1.25, 1.5, 2 ];
const QUALITY = 'dk-video-quality';
const SPEED = 'dk-video-speed';
const CAPTIONS = 'dk-video-captions';

let hlsComing = null;

/** hls.js, from this site's own copy, the first time a video is opened. Resolves either way. */
export function loadHls() {
	if ( typeof Hls !== 'undefined' ) {
		return Promise.resolve();
	}
	if ( ! hlsComing ) {
		hlsComing = new Promise( ( resolve ) => {
			document.head.append( h( 'script', { src: '/vendor/hls.min.js', onload: resolve, onerror: resolve } ) );
		} );
	}
	return hlsComing;
}

/**
 * How this browser plays an HLS stream: 'hls.js', 'native' (Safari's own),
 * or 'direct' (it can't; the plain file is all there is to try).
 *
 * @param {Object} win window, or a stand-in for it.
 * @param {Function} canPlay (mime) => boolean, the video element's answer.
 */
export function hlsPath( win, canPlay ) {
	if ( win.Hls && 'MediaSource' in win && win.Hls.isSupported() ) {
		return 'hls.js';
	}
	return canPlay( 'application/vnd.apple.mpegurl' ) ? 'native' : 'direct';
}

/** Apple ships no software AV1 decoder; Chrome and Firefox bring their own. */
function canDecodeAV1() {
	const type = 'video/mp4; codecs="av01.0.05M.08"';
	try {
		if ( window.MediaSource && window.MediaSource.isTypeSupported ) {
			return window.MediaSource.isTypeSupported( type );
		}
		if ( window.ManagedMediaSource && window.ManagedMediaSource.isTypeSupported ) {
			return window.ManagedMediaSource.isTypeSupported( type );
		}
		return document.createElement( 'video' ).canPlayType( type ) !== '';
	} catch ( err ) {
		return false;
	}
}

/** A rendition's name, by the short side of its picture: an upright phone video at 1080x1920 is 1080p too. */
export function levelLabel( level ) {
	const w = level && level.width;
	const height = level && level.height;
	return w && height ? Math.min( w, height ) + 'p' : 'Audio only';
}

function speedLabel( rate ) {
	return ( rate === 1 ? '1' : String( rate ).replace( /^0\./, '.' ) ) + '×';
}

/**
 * Put a release's video in `stage`, and its controls in `bar`.
 *
 * @param {HTMLElement} stage Where the picture goes.
 * @param {HTMLElement} bar Where quality, speed and captions go.
 * @param {Object} item A video from the catalog.
 * @param {{start?: number}} [options] start: seconds in, from ?t=.
 * @return {{video: HTMLVideoElement, destroy: Function}}
 */
export function mountVideo( stage, bar, item, { start = 0 } = {} ) {
	const master = pinned( item.cid, 'master.m3u8' );
	const video = h( 'video', { controls: true, playsInline: true, preload: 'metadata' } );
	// A still pinned beside the stream. One that isn't there leaves the video as it is with none.
	// Under a content warning there is no picture until the reader asks for it.
	if ( item.poster && ! item.warning ) {
		video.poster = item.poster;
	}
	const player = { hls: null, src: master, audioOnly: false, gone: false };
	const qualityRow = h( 'span', { class: 'row quality' } );
	const speedRow = h( 'span', { class: 'row speed' } );
	const ccRow = h( 'span', { class: 'row cc' } );
	stage.replaceChildren( video );
	bar.replaceChildren( qualityRow, speedRow, ccRow );

	if ( start > 0 ) {
		video.addEventListener( 'loadedmetadata', () => {
			video.currentTime = isFinite( video.duration ) ? Math.min( start, video.duration ) : start;
		}, { once: true } );
	}

	speed( speedRow, video );
	if ( item.captions ) {
		captions( ccRow, video, item );
	}
	if ( item.warning ) {
		veil( stage, item.warning );
	}

	function say( kind ) {
		const cannot = kind === 'av1';
		stage.replaceChildren( h( 'div', { class: 'cannot', role: 'alert' },
			h( 'strong', null, cannot ? 'This browser can’t play this video.' : 'This video didn’t load.' ),
			h( 'p', null, cannot
				? 'It’s encoded in AV1, which is royalty-free, and that’s why we use it. Safari plays AV1 only on Macs with an M3 or newer and on iPhone 15 Pro or newer. Firefox and Chrome play it on any computer.'
				: 'This browser can decode it, so the stream itself didn’t arrive. If this link plays, the video is here and the fault is in the player:' ),
			h( 'a', { href: master, rel: 'nofollow' }, master ) ) );
		bar.replaceChildren();
	}

	function direct() {
		if ( player.gone ) {
			return;
		}
		qualityRow.replaceChildren();
		video.addEventListener( 'error', () => say( canDecodeAV1() ? 'fetch' : 'av1' ), { once: true } );
		video.src = pinned( item.cid );
	}

	function attach( url, options ) {
		const instance = new Hls( options || {} );
		player.hls = instance;
		instance.on( Hls.Events.ERROR, ( event, data ) => {
			if ( ! data.fatal || instance !== player.hls ) {
				return;
			}
			instance.destroy();
			player.hls = null;
			// A media fault where there is no AV1 decoder is the decoder. Anything else: most often this CID
			// is the plain file, not a folder with a stream in it.
			if ( data.type === Hls.ErrorTypes.MEDIA_ERROR && ! canDecodeAV1() ) {
				say( 'av1' );
			} else {
				direct();
			}
		} );
		instance.loadSource( url );
		instance.attachMedia( video );
		return instance;
	}

	// "Audio only" can't be a level switch: hls.js can't take the picture out of a stream that is already
	// playing. It loads the audio stream's own playlist; choosing a picture again reloads the master at that
	// level. Both from the same moment, still playing if it was.
	function reload( url, level ) {
		const at = video.currentTime;
		const playing = ! video.paused;
		if ( player.hls ) {
			player.hls.destroy();
		}
		const instance = attach( url, { startPosition: at, startLevel: level } );
		instance.on( Hls.Events.MANIFEST_PARSED, () => {
			if ( level >= 0 ) {
				instance.currentLevel = level;
			}
			if ( playing ) {
				video.play().catch( () => {} );
			}
		} );
	}

	function quality( levels ) {
		if ( levels.length < 2 ) {
			return;
		}
		const choices = [ { value: 'auto', text: 'Auto', index: -1 } ].concat(
			levels.map( ( level, index ) => ( { value: levelLabel( level ), text: levelLabel( level ), index, level } ) )
				.sort( ( a, b ) => ( ( b.level.height || 0 ) * ( b.level.width || 0 ) ) - ( ( a.level.height || 0 ) * ( a.level.width || 0 ) ) ) );
		const buttons = choices.map( ( choice ) => h( 'button', {
			type: 'button', 'aria-pressed': 'false', onclick: () => {
				choose( choice );
				keep( QUALITY, choice.value );
				paint( choice.value );
			},
		}, choice.text ) );
		function paint( value ) {
			buttons.forEach( ( button, i ) => button.setAttribute( 'aria-pressed', String( choices[ i ].value === value ) ) );
		}
		function choose( choice ) {
			if ( choice.value === 'Audio only' ) {
				if ( ! player.audioOnly ) {
					player.audioOnly = true;
					reload( choice.level.uri || [].concat( choice.level.url )[ 0 ], -1 );
				}
				return;
			}
			if ( player.audioOnly ) {
				player.audioOnly = false;
				reload( player.src, choice.index );
				return;
			}
			player.hls.currentLevel = choice.index;
		}
		qualityRow.replaceChildren( h( 'span', { class: 'label' }, 'Quality' ), ...buttons );
		// What this reader chose last time, where this video has it: someone on a tether picks 360p for the evening.
		const wanted = choices.find( ( c ) => c.value === kept( QUALITY, 'auto' ) );
		if ( wanted && wanted.index !== -1 ) {
			choose( wanted );
		}
		paint( wanted ? wanted.value : 'auto' );
	}

	// A webm that was never encoded here is the file itself: asking for a stream first would only be a 404.
	const streamFirst = item.hls || item.fileType !== 'video/webm';
	loadHls().then( () => {
		if ( player.gone ) {
			return;
		}
		const path = streamFirst ? hlsPath( window, ( type ) => video.canPlayType( type ) !== '' ) : 'direct';
		if ( path === 'hls.js' ) {
			const first = attach( master );
			first.on( Hls.Events.MANIFEST_PARSED, () => {
				try {
					quality( first.levels || [] );
				} catch ( err ) {
					// A broken row must never cost anyone the video.
				}
			} );
		} else if ( path === 'native' ) {
			// Safari picks the rendition itself, so there is no ladder to offer.
			video.addEventListener( 'error', () => ( canDecodeAV1() ? direct() : say( 'av1' ) ), { once: true } );
			video.src = master;
		} else {
			direct();
		}
	} );

	return {
		video,
		destroy() {
			player.gone = true;
			if ( player.hls ) {
				player.hls.destroy();
				player.hls = null;
			}
			video.pause();
			video.removeAttribute( 'src' );
			video.load();
		},
	};
}

/** Speed, pitch kept (the browser's default): a tune being learned wants .75×. Remembered across videos. */
function speed( row, media ) {
	const set = ( rate ) => {
		// A new source resets playbackRate to the default, so both are set.
		media.defaultPlaybackRate = rate;
		media.playbackRate = rate;
	};
	const buttons = SPEEDS.map( ( rate ) => h( 'button', {
		type: 'button', 'aria-pressed': 'false', title: rate === 1 ? 'Normal speed' : rate + '× speed, pitch kept',
		onclick: () => {
			set( rate );
			keep( SPEED, String( rate ) );
		},
	}, speedLabel( rate ) ) );
	const paint = () => buttons.forEach( ( button, i ) => button.setAttribute( 'aria-pressed', String( SPEEDS[ i ] === media.playbackRate ) ) );
	const wanted = () => ( SPEEDS.includes( Number( kept( SPEED, '1' ) ) ) ? Number( kept( SPEED, '1' ) ) : 1 );
	media.addEventListener( 'ratechange', paint );
	media.addEventListener( 'loadedmetadata', () => {
		if ( media.playbackRate !== wanted() ) {
			set( wanted() );
		}
	} );
	set( wanted() );
	paint();
	row.replaceChildren( h( 'span', { class: 'label' }, 'Speed' ), ...buttons );
}

/** Captions from the wiki, as a real text track: on unless this reader turned them off. */
function captions( row, video, item ) {
	captionsOf( item ).then( ( vtt ) => {
		if ( ! vtt ) {
			return;
		}
		const track = h( 'track', { kind: 'subtitles', label: 'Captions', srclang: 'en', src: URL.createObjectURL( new Blob( [ vtt ], { type: 'text/vtt' } ) ) } );
		video.append( track );
		const textTrack = () => track.track || ( video.textTracks && video.textTracks[ 0 ] );
		const button = h( 'button', { type: 'button', 'aria-pressed': 'false', title: 'Captions on or off', onclick: () => {
			const on = ! ( textTrack() && textTrack().mode === 'showing' );
			show( on );
			keep( CAPTIONS, on ? 'on' : 'off' );
		} }, 'CC' );
		function show( on ) {
			if ( textTrack() ) {
				textTrack().mode = on ? 'showing' : 'hidden';
			}
			button.setAttribute( 'aria-pressed', String( on ) );
		}
		if ( video.textTracks && video.textTracks.addEventListener ) {
			// The browser's own CC menu turns it too; the button follows.
			video.textTracks.addEventListener( 'change', () => button.setAttribute( 'aria-pressed', String( !! textTrack() && textTrack().mode === 'showing' ) ) );
		}
		row.replaceChildren( button );
		show( kept( CAPTIONS, 'on' ) !== 'off' );
	} );
}

/** A content warning from the Release page: its words over the player, and no picture, until the reader says so. */
function veil( stage, words ) {
	const cover = h( 'div', { class: 'veil' },
		h( 'strong', null, '⚠ Content warning' ),
		h( 'p', null, words ),
		h( 'button', { type: 'button', onclick: () => cover.remove() }, 'Show the video' ) );
	stage.append( cover );
}
