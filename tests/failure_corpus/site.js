// The demo shop. ?f=<fault> breaks one thing on purpose, or changes the page
// harmlessly (the "ui-" ones); STORY.md says what a healthy page does.
const http = require('http');

const page = (f) => {
  const on = (...x) => x.includes(f);
  const pay = on('ui-renamed') ? 'Place order' : 'Pay';
  const payId = on('ui-id') ? 'checkout' : 'pay';
  const items = on('empty') ? [] : on('order') ? ['Cup', 'Pen', 'Bag'] : ['Pen', 'Bag', 'Cup'];
  const button = on('nopay') ? '' : `<button id="${payId}" disabled>${pay}</button>`;
  return `<!doctype html><meta charset="utf-8"><title>Shop</title>
<style>body{font:16px sans-serif;margin:24px}.layer{position:fixed;inset:0;background:#0006;color:#fff;display:grid;place-items:center}
.bar{position:fixed;inset:auto 0 0 0;height:75%;background:#222;color:#fff;padding:16px}.err{color:#b00}[hidden]{display:none!important}</style>
<h1>${on('garbled') ? '????' : 'Shop'}</h1>
<ul id="list">${items.map((i) => `<li>${i} - ${on('currency') ? '10 EGP' : '10 USD'} <button data-i="${i}">Add</button></li>`).join('')}</ul>
<p>Cart: <b id="count">0</b> · Total: <b id="total">0 USD</b></p>
<p><input id="coupon" placeholder="Coupon"> <button id="apply">Apply</button></p>
<p><input id="email" placeholder="Email"> <span id="mail" class="err"></span></p>
${on('ui-menu') ? `<button id="more">More</button><div id="menu" hidden>${button}</div>`
    : on('ui-frame') ? `<iframe title="Payment" srcdoc="<button>Pay</button>"></iframe>` : `<p>${button}</p>`}
<p id="msg"></p><p><a href="${on('help404') ? '/nothing' : '/help'}">Help</a> <button id="terms">Terms</button> <button id="reports">Reports</button></p>
<div id="dialog" class="layer" hidden><div><p>Terms of sale</p><button id="close">Close</button></div></div>
${on('stuck') ? '<div class="layer">Loading…</div>' : ''}${on('ui-cookies') ? '<div class="bar" id="bar">We use cookies <button id="ok">Accept</button></div>' : ''}
<script>
${on('crash') ? "document.getElementById('list').innerHTML='';null.start();" : ''}
const $=(i)=>document.getElementById(i);let n=0,off=0;const pay=$('${payId}');
const draw=()=>{$('count').textContent=n;$('total').textContent=(n*10-off${on('total') ? '+5' : ''})+' USD';
 if(pay)pay.disabled=${on('disabled') ? 'true' : 'n===0'};};
document.querySelectorAll('[data-i]').forEach(b=>b.onclick=()=>{setTimeout(()=>{n+=${on('noadd') ? 0 : on('double') ? 2 : 1};draw()},150)});
$('apply').onclick=()=>{if($('coupon').value==='SAVE5'&&!${on('coupon')})off=5;draw()};
$('email').onchange=()=>{$('mail').textContent=/@/.test($('email').value)||${on('email')}?'':'Enter a valid email'};
if(pay)pay.onclick=async()=>{${on('dead') ? 'return;' : ''}$('msg').textContent='Paying…';${on('spin') ? 'return;' : ''}
 const r=await fetch('/api/pay${on('api') ? '?fail=1' : ''}');${on('home') ? "location.href='/shop';return;" : ''}
 $('msg').textContent=r.ok?'Order confirmed':'Something went wrong';};
$('terms').onclick=()=>{$('dialog').hidden=false};$('close').onclick=()=>{$('dialog').hidden=${on('dialog') ? 'false' : 'true'}};
$('reports').onclick=()=>{$('msg').textContent='Loading reports…';setTimeout(()=>{$('msg').textContent='3 reports'},3000)};
if($('ok'))$('ok').onclick=()=>$('bar').remove();if($('more'))$('more').onclick=()=>{$('menu').hidden=false};
</script>`;
};
const plain = (title, text) => `<!doctype html><title>${title}</title><h1>${title}</h1><p>${text}</p>`;

module.exports = () => new Promise((done) => {
  const server = http.createServer((q, r) => {
    const u = new URL(q.url, 'http://x');
    const f = u.searchParams.get('f') || '';
    const send = (code, body) => { r.writeHead(code, { 'content-type': 'text/html; charset=utf-8' }); r.end(body); };
    if (u.pathname === '/api/pay') return send(u.searchParams.get('fail') ? 500 : 200, '{}');
    if (u.pathname === '/help') return send(200, plain('Help', 'How can we help?'));
    if (u.pathname !== '/shop') return send(404, plain('Page not found', 'There is nothing here.'));
    if (f === 'reset') return q.socket.destroy();
    if (f === 'hang') return undefined;
    if (f === 'e500') return send(500, plain('Internal Server Error', 'Unhandled exception in CartController'));
    if (f === 'e502') return send(502, plain('502 Bad Gateway', 'nginx'));
    if (f === 'e503') return send(503, plain('503 Service Unavailable', 'nginx'));
    if (f === 'maintenance') return send(200, plain('We will be back soon', 'Planned maintenance until 18:00.'));
    return send(200, page(f));
  });
  server.listen(0, '127.0.0.1', () => done(server));
});
