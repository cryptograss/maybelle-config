/**
 * The page is built from nodes, never from strings of HTML: every title,
 * description and name on it was typed into a wiki page by somebody, and a
 * node's text can't be anything but text.
 *
 * @param {string} tag
 * @param {?Object} props class, dataset, on<event>, a property of the node, or an attribute.
 * @param {...(Node|string|number|null|false|Array)} kids
 * @return {HTMLElement}
 */
export function h( tag, props, ...kids ) {
	const node = document.createElement( tag );
	for ( const [ key, value ] of Object.entries( props || {} ) ) {
		if ( value === null || value === undefined || value === false ) {
			continue;
		}
		if ( key === 'class' ) {
			node.className = value;
		} else if ( key === 'dataset' ) {
			Object.assign( node.dataset, value );
		} else if ( key.startsWith( 'on' ) && typeof value === 'function' ) {
			node.addEventListener( key.slice( 2 ), value );
		} else if ( key in node && ! key.startsWith( 'aria-' ) ) {
			node[ key ] = value;
		} else {
			node.setAttribute( key, value === true ? '' : value );
		}
	}
	for ( const kid of kids.flat( Infinity ) ) {
		if ( kid === null || kid === undefined || kid === false || kid === '' ) {
			continue;
		}
		node.append( kid.nodeType ? kid : document.createTextNode( String( kid ) ) );
	}
	return node;
}

/** What the browser kept for this reader, or `fallback`: storage throws in private windows. */
export function kept( key, fallback = null ) {
	try {
		const value = window.localStorage.getItem( key );
		return value === null ? fallback : value;
	} catch ( err ) {
		return fallback;
	}
}

export function keep( key, value ) {
	try {
		window.localStorage.setItem( key, value );
	} catch ( err ) {
		// The choice holds for this page view only.
	}
}
