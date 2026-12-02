// Picks the skin before the page paints. Shared by the console and the reading view.
// ?skin=<id> shows one without saving it; the picker in the console saves the choice.
(() => {
  'use strict';
  const SKINS = [
    {id: 'neon', name: '霓虹', fx: 'cyber'},
    {id: 'sunset', name: '落日', fx: 'cyber'},
    {id: 'terminal', name: '终端', fx: 'cyber'},
    {id: 'midnight', name: '午夜', fx: 'soft'},
    {id: 'amber', name: '暖灯', fx: 'soft'},
    {id: 'paper', name: '白昼', fx: 'soft'},
  ];
  const KEY = 'nightdesk.skin';
  const find = id => SKINS.find(s => s.id === id);
  const apply = id => {
    const skin = find(id) || SKINS[0], root = document.documentElement;
    root.dataset.skin = skin.id;
    root.dataset.fx = skin.fx;
    return skin.id;
  };
  let saved = null;
  try { saved = localStorage.getItem(KEY); } catch (e) { /* private mode: fall back to the default */ }
  const asked = new URLSearchParams(location.search).get('skin');
  let current = apply(find(asked) ? asked : saved);
  window.NightdeskSkin = {
    list: SKINS,
    get: () => current,
    set(id) {
      current = apply(id);
      try { localStorage.setItem(KEY, current); } catch (e) { /* still applied for this page */ }
      return current;
    },
  };
  // A reading view left open in another tab follows the console.
  window.addEventListener('storage', e => { if (e.key === KEY && find(e.newValue)) current = apply(e.newValue); });
})();
