import policy from '../contracts/surfaces.json' with {type:'json'};

export const within=(path,prefix)=>path===prefix || path.startsWith(prefix.replace(/\/$/,'')+'/');

// Input has already been URL-decoded once, exactly as in the Python guard.
export function normalizedPath(path){
 if(typeof path!=='string' || !path.startsWith('/') || /[\\%?#\u0000-\u001f\u007f]/.test(path)
   || path.split('/').some(part=>part==='.' || part==='..'))throw Error('invalid_address');
 path='/'+path.toLowerCase().split('/').filter(Boolean).join('/');
 if(path.endsWith('/index.html'))return path.slice(0,-11) || '/';
 return path.endsWith('.html') ? path.slice(0,-5) || '/':path;
}

export function classify(path,surfaces){
 path=normalizedPath(path);
 if(policy.protected_exact.includes(path) || policy.protected_prefixes.some(prefix=>within(path,prefix)))return 'private';
 if(policy.booking_api_prefixes.some(prefix=>within(path,prefix)))return 'booking';
 const exact=surfaces.find(item=>item.path.toLowerCase()===path);
 if(exact)return exact.class;
 return surfaces.filter(item=>item.path!=='/' && within(path,item.path.toLowerCase()))
   .sort((a,b)=>b.path.length-a.path.length)[0]?.class || 'general';
}

// For websites with prebuilt ON/OFF page variants only (`routing.mjs` and the React bindings, version 1 installations):
// the page addresses (`page_prefixes`: `/booking`, `/book`, ...) are booking too. A website that draws its own pages
// installs neither and owns every address outside `/api` (chunk 04 D1); `classify` above is the one the application
// shares (`surfaces.py`).
export function classifyPrebuilt(path,surfaces){
 const kind=classify(path,surfaces);
 // As before the split: only a protected address outranks a page prefix; no declared surface reopens one.
 return kind!=='private' && policy.page_prefixes.some(prefix=>within(normalizedPath(path),prefix))?'booking':kind;
}

// The addresses 2.0 no longer has (contract §22): every old page and staff data address is `absent`, answered as an
// address this website never had (the client pages included: a client website never names or points to the room),
// except the Google approval page and its steps. `null` otherwise.
export function retired(path){
 path=normalizedPath(path);
 if(policy.retired_kept.includes(path))return null;
 return policy.retired_prefixes.some(prefix=>within(path,prefix))?'absent':null;
}
