/*LunkAgent injected JS, runs on every navigation via WebKit2 UserScript at end of document*/

(function() {
  'use strict';

  //Force dark mode
  document.documentElement.classList.add('dark');

  //Portrait and narrow detection via JS not media queries
  //Wayland does not report rotated displays as portrait
  //Half a vertical monitor is landscape but too narrow for rail and sidebar side by side
  function _updatePortrait() {
    var el = document.documentElement;
    if (window.innerHeight > window.innerWidth || window.innerWidth < 700) {
      el.classList.add('lunk-vertical');
    } else {
      el.classList.remove('lunk-vertical');
    }
  }
  _updatePortrait();
  window.addEventListener('resize', _updatePortrait);

  //Auto scroll fix
  //The scroll pinning system loses pin during DOM rerenders
  //A programmatic scrollTop write gets misdetected as user scroll up
  //This sets _scrollPinned to false and the restore anchors to an older row
  //The fix wraps _captureMessageScrollSnapshot to force pinned true while streaming
  function _isStreaming() {
    try { return (typeof S !== 'undefined' && S && (S.busy || S.activeStreamId)); }
    catch(_) {}
    try { return document.body.getAttribute('data-busy') === '1'; }
    catch(_) {}
    return false;
  }

  function _patchScrollSnapshot() {
    if (window._lunkSnapPatched || typeof _captureMessageScrollSnapshot !== 'function') return;
    window._lunkSnapPatched = true;
    var _origCapture = _captureMessageScrollSnapshot;
    _captureMessageScrollSnapshot = function() {
      var snap = _origCapture.apply(this, arguments);
      //During active streaming force pinned state so DOM rerenders preserve the tail position
      if (snap && _isStreaming()) {
        snap.pinned = true;
        snap.userUnpinned = false;
      }
      return snap;
    };
    if (typeof send === 'function' && !window._lunkSendPatched) {
      window._lunkSendPatched = true;
      var _origSend = send;
      send = function() {
        var ret = _origSend.apply(this, arguments);
        setTimeout(function() {
          if (typeof scrollToBottom === 'function') scrollToBottom();
        }, 300);
        return ret;
      };
    }
  }
  _patchScrollSnapshot();
  setTimeout(_patchScrollSnapshot, 2000);

  //Bridge sendBrowserNotification to native for sound
  function _wrapNotify() {
    if (typeof sendBrowserNotification === 'function' && !window._lunkNotifyWrapped) {
      window._lunkNotifyWrapped = true;
      var _orig = sendBrowserNotification;
      sendBrowserNotification = function(title, body, opts) {
        try {
          window.webkit.messageHandlers.lunkNotify.postMessage(
            { title: title || '', body: body || '' }
          );
        } catch(_) {}
        return _orig.apply(this, arguments);
      };
    }
  }
  _wrapNotify();
  //sendBrowserNotification may be defined after our script, retry on a delay
  setTimeout(_wrapNotify, 2000);
  setTimeout(_wrapNotify, 5000);

  //Watch title for the dot prefix which marks attention
  //WebKit2 notify title signal is unreliable for JS set document title
  //Observe the DOM title element directly and post to native
  var _titleObserver = new MutationObserver(function() {
    var t = document.title || '';
    if (t.startsWith('\u25CF')) {
      try {
        window.webkit.messageHandlers.lunkNotify.postMessage(
          { title: 'attention', body: t.replace(/^\u25CF\s*/, '') }
        );
      } catch(_) {}
    }
  });
  var _titleEl = document.querySelector('title');
  if (_titleEl) {
    _titleObserver.observe(_titleEl, { childList: true });
  } else {
    document.addEventListener('DOMContentLoaded', function() {
      var te = document.querySelector('title');
      if (te) _titleObserver.observe(te, { childList: true });
    });
  }
})();

//Pane buttons in the sidebar
//The native side opens the window, the page only reports the click
(function() {
  var ICONS = {
    usage: '<path d="M3 17V9m5 8V5m5 12v-6m5 6V7"/>',
    vault: '<circle cx="6" cy="7" r="2.2"/><circle cx="18" cy="7" r="2.2"/>' +
           '<circle cx="12" cy="17" r="2.2"/><path d="M7.6 8.4 10.6 15M16.4 8.4 13.4 15M8.2 7h7.6"/>'
  };
  var TITLES = { usage: 'Usage', vault: 'Vault' };

  function addButton(nav, name) {
    if (nav.querySelector('[data-lunk-pane="' + name + '"]')) return;
    var b = document.createElement('button');
    b.className = 'nav-tab';
    b.type = 'button';
    b.title = TITLES[name];
    b.setAttribute('aria-label', TITLES[name]);
    b.setAttribute('data-lunk-pane', name);
    b.innerHTML = '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" ' +
      'stroke="currentColor" stroke-width="1.6" stroke-linecap="round" ' +
      'stroke-linejoin="round">' + ICONS[name] + '</svg>';
    b.addEventListener('click', function(ev) {
      ev.preventDefault();
      ev.stopPropagation();
      try {
        window.webkit.messageHandlers.lunkPane.postMessage({ pane: name });
      } catch (_) {}
    });
    nav.appendChild(b);
  }

  function addAll() {
    var nav = document.querySelector('.sidebar-nav');
    if (!nav) return;
    addButton(nav, 'usage');
    addButton(nav, 'vault');
  }

  addAll();
  //The sidebar is re-rendered on some navigation, so watch for it
  var obs = new MutationObserver(addAll);
  obs.observe(document.body, { childList: true, subtree: true });
  document.addEventListener('DOMContentLoaded', addAll);
})();

//Smart mode bridge
//Adds a SMART toggle chip beside the model chip and a red STOP chip
//Wraps the page global send() while smart mode is on
(function() {
  'use strict';
  if (window._lunkSmartInit) return;
  window._lunkSmartInit = true;

  var LS_KEY = 'lunk-smart';
  var RUNNING = ['orchestrator', 'worker', 'validator'];

  function smartOn() {
    try { return localStorage.getItem(LS_KEY) === '1'; } catch (_) { return false; }
  }

  function setSmart(on) {
    try { localStorage.setItem(LS_KEY, on ? '1' : '0'); } catch (_) {}
  }

  //Post one message to the native handler. False when the handler is absent.
  function orch(msg) {
    try {
      window.webkit.messageHandlers.lunkOrch.postMessage(msg);
      return true;
    } catch (_) {
      return false;
    }
  }

  function makeChip(id, label) {
    var b = document.createElement('button');
    b.type = 'button';
    b.id = id;
    //Reuse the model chip class so the look matches with no new CSS
    b.className = 'composer-model-chip';
    b.textContent = label;
    return b;
  }

  var smartChip = null;
  var stopChip = null;

  function renderSmart() {
    if (!smartChip) return;
    var on = smartOn();
    smartChip.classList.toggle('active', on);
    smartChip.title = on ? 'Smart mode on' : 'Smart mode off';
    smartChip.setAttribute('aria-pressed', on ? 'true' : 'false');
  }

  function addChips() {
    if (document.getElementById('lunkSmartChip')) return;
    var model = document.getElementById('composerModelChip');
    if (!model || !model.parentNode || !model.parentNode.parentNode) return;
    var hold = model.parentNode;
    var row = hold.parentNode;

    smartChip = makeChip('lunkSmartChip', 'SMART');
    smartChip.addEventListener('click', function(ev) {
      ev.preventDefault();
      var on = !smartOn();
      setSmart(on);
      renderSmart();
      orch({ action: 'set_mode', mode: on ? 'smart' : 'direct' });
    });

    stopChip = makeChip('lunkStopChip', 'STOP');
    stopChip.style.color = '#ef4444';
    stopChip.style.fontWeight = '700';
    stopChip.style.display = 'none';
    stopChip.addEventListener('click', function(ev) {
      ev.preventDefault();
      orch({ action: 'stop' });
    });

    row.insertBefore(smartChip, hold);
    row.insertBefore(stopChip, hold);
    renderSmart();
  }

  //Wrap send and keep any earlier wrap in the chain
  function wrapSend() {
    if (typeof send !== 'function' || window._lunkSmartSendPatched) return;
    window._lunkSmartSendPatched = true;
    var prev = send;
    send = function() {
      var box = document.getElementById('msg');
      var text = box ? String(box.value || '').trim() : '';
      if (smartOn() && text) {
        if (!orch({ action: 'send', prompt: text, mode: 'smart' })) {
          //No native handler, so run the page path and keep the prompt
          return prev.apply(this, arguments);
        }
        box.value = '';
        if (typeof autoResize === 'function') autoResize();
        return;
      }
      return prev.apply(this, arguments);
    };
  }

  //Native side sends phase updates with window.postMessage
  window.addEventListener('message', function(ev) {
    var d = ev.data;
    if (!d || d.lunk !== 'phase' || !stopChip) return;
    stopChip.style.display = RUNNING.indexOf(d.phase) !== -1 ? '' : 'none';
  });

  addChips();
  wrapSend();
  //The page defines send() and the composer late, so retry on a delay
  setTimeout(function() { addChips(); wrapSend(); }, 2000);
  setTimeout(wrapSend, 5000);
  document.addEventListener('DOMContentLoaded', function() { addChips(); wrapSend(); });

  //The composer is re-rendered on session change, so watch for it
  if (document.body) {
    new MutationObserver(function() {
      if (!document.getElementById('lunkSmartChip')) addChips();
    }).observe(document.body, { childList: true, subtree: true });
  }
})();
