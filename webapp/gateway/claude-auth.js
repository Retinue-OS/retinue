// The script of the /claude-auth page the gateway renders itself
// (scripts/web-gateway.py, _render_claude_auth_html): the two-step browser
// sign-in, once per card. Start asks the gateway for an authorize URL for the
// card's sign-in (its data-signin: "main", or "remote" for the Claude Code
// remote gateway's own) and shows the link to it; Complete hands the pasted
// code back, and the page either reloads or, when the agent container
// restarts (main sign-in only), waits for the gateway to come back. Each
// card's elements carry its data-suffix ("" for the main card) in their ids.
//
// It used to be written into the page. It is a file of the dashboard's own
// because the pages' Content-Security-Policy runs scripts only from such
// files (docs/dashboard.md, "The Content-Security-Policy"). A classic script
// at the end of the body, where the inline script stood; written for old
// WebViews too, as that one was.
(function () {
  function el(id, sfx) { return document.getElementById(id + sfx); }

  function setResult(sfx, msg, bad) {
    var node = el('result', sfx);
    if (!node) return;
    node.textContent = msg;
    node.style.color = bad ? 'var(--high)' : 'var(--ok)';
  }

  // Grace period before polling: the container needs a moment to go down, or
  // the first poll still reaches the old gateway and reloads straight into
  // the dying one.
  function pollBack() {
    setTimeout(function () {
      setInterval(function () {
        fetch('/claude-auth/status', { cache: 'no-store' }).then(function (r) {
          if (r.ok) location.reload();
        }).catch(function () {});
      }, 3000);
    }, 8000);
  }

  function setup(startBtn) {
    var sfx = startBtn.getAttribute('data-suffix') || '';
    var signin = startBtn.getAttribute('data-signin') || 'main';
    var attempt = null;

    startBtn.onclick = function () {
      var b = this;
      b.disabled = true;
      fetch('/claude-auth/login/start', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ signin: signin }),
      })
        .then(function (r) { return r.json().then(function (d) { return { r: r, d: d }; }); })
        .then(function (x) {
          if (!x.r.ok) throw new Error(x.d.error || ('HTTP ' + x.r.status));
          attempt = x.d.attempt;
          el('authlink', sfx).href = x.d.url;
          el('flow', sfx).style.display = '';
          b.style.display = 'none';
          setResult(sfx, '');
        })
        .catch(function (e) {
          setResult(sfx, 'Could not start the sign-in: ' + e.message, true);
          b.disabled = false;
        });
    };

    var finishBtn = el('finish', sfx);
    if (finishBtn) finishBtn.onclick = function () {
      var b = this;
      var code = el('code', sfx).value.trim();
      if (!code) { setResult(sfx, 'Paste the code first.', true); return; }
      b.disabled = true;
      // The remote card has no restart checkbox: its restart is not optional.
      var restartBox = el('restart', sfx);
      fetch('/claude-auth/login/finish', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ attempt: attempt, code: code, signin: signin,
          restart: restartBox ? restartBox.checked : true }),
      })
        .then(function (r) { return r.json().then(function (d) { return { r: r, d: d }; }); })
        .then(function (x) {
          if (!x.r.ok || !x.d.ok) throw new Error(x.d.error || ('HTTP ' + x.r.status));
          if (x.d.restarting) {
            setResult(sfx, 'Signed in. Restarting the agent container — this page reconnects automatically…');
            pollBack();
          } else if (x.d.gateway_restart && !x.d.gateway_restart.ok) {
            // Signed in all the same: the tokens are installed, only the
            // restart request did not get through. The gateway notices the
            // new sign-in by itself (its stamp) — unless it is not running.
            setResult(sfx, 'Signed in, but the remote gateway did not answer the restart ' +
              'request (' + (x.d.gateway_restart.error || 'unknown error') + '). It restarts ' +
              'on the new sign-in by itself within seconds if it is running; if the card ' +
              'still says "not reachable" after a reload, restart the retinue container.', true);
          } else {
            setResult(sfx, x.d.gateway_restart
              ? 'Signed in. The remote gateway is restarting. Reloading…'
              : 'Signed in. Reloading…');
            setTimeout(function () { location.reload(); }, x.d.gateway_restart ? 4000 : 1200);
          }
        })
        .catch(function (e) { setResult(sfx, 'Sign-in failed: ' + e.message, true); b.disabled = false; });
    };
  }

  var starts = document.querySelectorAll('.js-signin-start');
  for (var i = 0; i < starts.length; i++) setup(starts[i]);
})();
