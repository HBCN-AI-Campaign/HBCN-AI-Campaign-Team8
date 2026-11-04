// Local vector illustrations; these are decorative avatars, not photos of real experts.
export function avatarFor(id:number){
 const variants=[
  {bg:'#e7edff',shirt:'#526dc0',skin:'#ecc4a5',hair:'#343b50',style:0},
  {bg:'#e2f1ed',shirt:'#488575',skin:'#e9bc9d',hair:'#3e3334',style:1},
  {bg:'#f8eadd',shirt:'#b48156',skin:'#f0c8aa',hair:'#433b37',style:2},
  {bg:'#e9edf3',shirt:'#6e819c',skin:'#e5bda0',hair:'#344154',style:0},
 ];
 const v=variants[Math.abs(Math.trunc(id))%variants.length];
 const hair=v.style===1?'<path d="M24 38C22 10 75 9 73 38L75 73 61 69 61 33C45 36 40 27 33 36L33 70 21 73Z" fill="'+v.hair+'"/>':'<path d="M25 39C20 11 71 9 73 37L67 46 64 31C49 38 37 28 31 40L30 49Z" fill="'+v.hair+'"/>';
 const glasses=v.style===2?'<g fill="none" stroke="#5c5353" stroke-width="1.8"><rect x="32" y="41" width="13" height="9" rx="3"/><rect x="51" y="41" width="13" height="9" rx="3"/><path d="M45 44h6"/></g>':'';
 return 'data:image/svg+xml;charset=utf-8,'+encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 96 96"><rect width="96" height="96" rx="26" fill="${v.bg}"/>${hair}<path d="M15 96C16 73 31 68 48 68S80 73 81 96" fill="${v.shirt}"/><path d="M40 60v14l8 7 8-7V60" fill="${v.skin}"/><path d="M32 72l16 9-7 11-9-20M64 72l-16 9 7 11 9-20" fill="#ffffff" opacity=".9"/><ellipse cx="48" cy="43" rx="20" ry="25" fill="${v.skin}"/>${v.style===1?'<path d="M28 37C28 15 65 11 69 35 56 33 47 28 43 25 40 32 35 35 28 37Z" fill="'+v.hair+'"/>':'<path d="M28 35C29 13 66 13 69 34 52 34 45 28 40 29L28 35Z" fill="'+v.hair+'"/>'}<g fill="#4e4240"><ellipse cx="39" cy="44" rx="1.6" ry="2"/><ellipse cx="57" cy="44" rx="1.6" ry="2"/></g>${glasses}<path d="M43 56q5 4 10 0" stroke="#aa7466" stroke-width="2" fill="none" stroke-linecap="round"/><path d="M48 45v5" stroke="#c59077" stroke-width="1.4" stroke-linecap="round"/></svg>`)
}
