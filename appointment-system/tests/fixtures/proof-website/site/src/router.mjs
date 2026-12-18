/** The proof website's own tiny router (history API only): Link, useLocation and useNavigate, the three members the
 * package's React bindings take from a website's router. */
import * as React from 'react';

const listeners=new Set();
const announce=()=>{for(const listener of [...listeners])listener();};
const address=()=>window.location.pathname+window.location.search+window.location.hash;
const subscribe=listener=>{listeners.add(listener);return()=>listeners.delete(listener);};
window.addEventListener('popstate',announce);

export function navigate(to,{replace=false}={}){
 if(typeof to!=='string' || !to.startsWith('/') || to.startsWith('//'))return;
 window.history[replace?'replaceState':'pushState'](null,'',to);window.scrollTo(0,0);announce();
}

export function useLocation(){
 const value=React.useSyncExternalStore(subscribe,address,address);
 return React.useMemo(()=>{const url=new URL(value,window.location.origin);
  return {pathname:url.pathname,search:url.search,hash:url.hash};},[value]);
}

export const useNavigate=()=>React.useCallback((to,options)=>navigate(to,options),[]);

export function Link({to,onClick,...props}){
 return React.createElement('a',{...props,href:to,onClick:event=>{
  onClick?.(event);
  if(event.defaultPrevented || event.button!==0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || props.target)return;
  event.preventDefault();navigate(to);
 }});
}
