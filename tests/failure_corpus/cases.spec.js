// 50 tests that fail on purpose, each for a cause we chose. The label is never
// in the title, the steps or the error: build.py writes it to labels.json.
const fs = require('fs');
const { test, expect } = require('../fixtures');
const T = { timeout: 1200 };
let base = '', server;
test.beforeAll(async () => { server = await require('./site.js')(); base = `http://127.0.0.1:${server.address().port}`; });
test.afterAll(() => { server.closeAllConnections(); server.close(); });
test.use({ viewport: { width: 640, height: 480 } });

let n = 0;
test.beforeEach(() => { n = 0; });
const step = (name, fn) => test.step(`Step ${++n} · ${name}`, fn);
const open = (p, f = '') => step('Open the shop', () => p.goto(`${base}/shop?f=${f}`, { timeout: 2500 }));
const add = (p, item = 'Pen') => step(`Click "Add" next to ${item}`, () => p.getByRole('listitem').filter({ hasText: item }).getByRole('button').click(T));
const click = (p, name) => step(`Click "${name}"`, () => p.getByRole('button', { name, exact: true }).click(T));
const see = (p, text) => step(`Verify: "${text}" is shown`, async () => {      // as the generated tests do it
  const ok = await p.getByText(text).first().waitFor(T).then(() => true, () => false);
  expect(ok, 'expected text: ' + text).toBeTruthy();
});
const has = (p, id, text) => step(`Verify: ${id} is "${text}"`, () => expect(p.locator('#' + id)).toHaveText(text, T));
const buy = async (p, f) => { await open(p, f); await add(p); await click(p, 'Pay'); await see(p, 'Order confirmed'); };

const A = 'app_bug', B = 'test_problem', E = 'environment';
const cases = [
  [A, 'The Pay button is gone', 'Pays for one item', (p) => buy(p, 'nopay')],
  [A, 'Pay stays disabled with an item in the cart', 'Pays for a pen', (p) => buy(p, 'disabled')],
  [A, 'Pay does nothing', 'Confirms the order', (p) => buy(p, 'dead')],
  [A, 'Paying never ends', 'Shows the confirmation', (p) => buy(p, 'spin')],
  [A, 'The payment API answers 500', 'Completes a payment', (p) => buy(p, 'api')],
  [A, 'Paying goes back to the start instead of confirming', 'Ends on the confirmation', (p) => buy(p, 'home')],
  [A, 'The loading layer never closes', 'Adds a pen', async (p) => { await open(p, 'stuck'); await add(p); }],
  [A, 'The total is 5 too high', 'Shows the total', async (p) => { await open(p, 'total'); await add(p); await has(p, 'total', '10 USD'); }],
  [A, 'Add does not change the cart', 'Counts the items', async (p) => { await open(p, 'noadd'); await add(p); await has(p, 'count', '1'); }],
  [A, 'Add puts two items in the cart', 'Adds one item', async (p) => { await open(p, 'double'); await add(p); await has(p, 'count', '1'); }],
  [A, 'The coupon is ignored', 'Applies a coupon', async (p) => { await open(p, 'coupon'); await add(p); await step('Type "SAVE5" into "Coupon"', () => p.fill('#coupon', 'SAVE5')); await click(p, 'Apply'); await has(p, 'total', '5 USD'); }],
  [A, 'Prices are in the wrong currency', 'Shows prices in USD', async (p) => { await open(p, 'currency'); await see(p, 'Pen - 10 USD'); }],
  [A, 'The product list is empty', 'Lists the products', async (p) => { await open(p, 'empty'); await see(p, 'Pen'); }],
  [A, 'Products are in the wrong order', 'Lists pens first', async (p) => { await open(p, 'order'); await step('Verify: the first product is "Pen"', () => expect(p.getByRole('listitem').first()).toContainText('Pen', T)); }],
  [A, 'The title shows broken characters', 'Shows the title', async (p) => { await open(p, 'garbled'); await see(p, 'Shop'); }],
  [A, 'The page script crashes, so nothing can be added', 'Adds a bag', async (p) => { await open(p, 'crash'); await add(p, 'Bag'); }],
  [A, 'A wrong email shows no message', 'Checks the email', async (p) => { await open(p, 'email'); await step('Type "nobody" into "Email"', async () => { await p.fill('#email', 'nobody'); await p.press('#email', 'Tab'); }); await see(p, 'Enter a valid email'); }],
  [A, 'The Help link leads to a missing page', 'Opens the help page', async (p) => { await open(p, 'help404'); await step('Click "Help"', () => p.getByRole('link', { name: 'Help' }).click(T)); await see(p, 'How can we help?'); }],
  [A, 'Close does not close the terms', 'Closes the terms', async (p) => { await open(p, 'dialog'); await click(p, 'Terms'); await click(p, 'Close'); await add(p); }],
  [A, 'The shop page itself answers 500', 'Opens the shop', async (p) => { await open(p, 'e500'); await see(p, 'Shop'); }],

  [B, 'Pay was renamed Place order', 'Pays for one pen', (p) => buy(p, 'ui-renamed')],
  [B, 'The id of Pay changed', 'Pays by card', async (p) => { await open(p, 'ui-id'); await add(p); await step('Click "Pay"', () => p.locator('#pay').click(T)); }],
  [B, 'Pay moved into the More menu', 'Pays from the cart', (p) => buy(p, 'ui-menu')],
  [B, 'Pay moved into a frame', 'Pays in the shop', (p) => buy(p, 'ui-frame')],
  [B, 'The test does not accept the new cookie bar', 'Buys with one click', (p) => buy(p, 'ui-cookies')],
  [B, 'The test pays with an empty cart', 'Pays right away', async (p) => { await open(p); await click(p, 'Pay'); }],
  [B, 'The locator matches three buttons', 'Adds an item', async (p) => { await open(p); await click(p, 'Add'); }],
  [B, 'The CSS selector is broken', 'Adds a cup', async (p) => { await open(p); await step('Click "Add"', () => p.locator('li[[button').click(T)); }],
  [B, 'The XPath is broken', 'Adds a second cup', async (p) => { await open(p); await step('Click "Add"', () => p.locator('xpath=//li[').click(T)); }],
  [B, 'The test expects a title the shop never had', 'Shows the shop name', async (p) => { await open(p); await see(p, 'My Store'); }],
  [B, 'The test expects an old price', 'Shows the pen price', async (p) => { await open(p); await see(p, 'Pen - 8 USD'); }],
  [B, 'The test adds two items and expects one', 'Counts two adds', async (p) => { await open(p); await add(p); await add(p, 'Bag'); await has(p, 'count', '1'); }],
  [B, 'The test reads the cart before it can change', 'Reads the count', async (p) => { await open(p); await add(p); await step('Verify: count is "1"', async () => { expect(await p.locator('#count').textContent()).toBe('1'); }); }],
  [B, 'The test waits 1 second for reports that may take 4', 'Loads the reports', async (p) => { await open(p); await click(p, 'Reports'); await see(p, '3 reports'); }],
  [B, 'The test opens a wrong path', 'Starts in the shop', async (p) => { await step('Open the shop', () => p.goto(`${base}/shopp`)); await see(p, 'Shop'); }],
  [B, 'A name in the test is misspelled', 'Pays for a cup', async (p) => { await open(p); await add(p, 'Cup'); await step('Click "Pay"', () => clik(p, 'Pay')); }],
  [B, 'The test uses a value that is null', 'Reads the total', async (p) => { await open(p); await step('Verify: the total has a currency', async () => { const m = (await p.locator('#total').textContent()).match(/EUR/); expect(m[0]).toBe('0'); }); }],
  [B, 'A helper file is missing', 'Uses the price list', async (p) => { await open(p); await step('Open the price list', () => require('./price-list.js')); }],

  [E, 'The address does not resolve', 'Opens the site', (p) => step('Open the shop', () => p.goto('http://shop.invalid/'))],
  [E, 'The server is not running', 'Visits the shop', (p) => step('Open the shop', () => p.goto('http://127.0.0.1:59999/shop'))],
  [E, 'The server drops the connection', 'Loads the shop', (p) => open(p, 'reset')],
  [E, 'The server never answers', 'Loads the first page', (p) => open(p, 'hang')],
  [E, 'The gateway answers 502', 'Shows the pens', async (p) => { await open(p, 'e502'); await see(p, 'Pen'); }],
  [E, 'The gateway answers 503', 'Shows the bags', async (p) => { await open(p, 'e503'); await add(p, 'Bag'); }],
  [E, 'The site is in maintenance', 'Shows the cups', async (p) => { await open(p, 'maintenance'); await see(p, 'Cup'); }],
  [E, 'HTTPS is not set up on the test server', 'Opens the secure shop', (p) => step('Open the shop', () => p.goto(base.replace('http:', 'https:') + '/shop'))],
  [E, 'The computer is offline', 'Opens the shop again', async (p) => { await step('Refresh the connection', () => p.context().setOffline(true)); await open(p); }],
  [E, 'The browser is closed during the test', 'Keeps shopping', async (p) => { await open(p); await step('Click "Add" next to Pen', async () => { await p.close(); await p.locator('li').first().click(T); }); }],
  [E, 'A password is not set', 'Signs in', async (p) => { await open(p); await step('Type into "Password"', async () => { await p.fill('#email', process.env.CORPUS_PASS || (() => { throw new Error("CORPUS_PASS is not set: add it to .env (copy .env.example) or to the run configuration's environment variables, then run again."); })()); }); }],
  [E, 'The stock service is down', 'Reads the stock', async (p) => { await open(p); await step('Open the stock service', () => fetch('http://127.0.0.1:59999/stock')); }],
];
const id = (i) => 'C' + String(i + 1).padStart(2, '0');
if (process.env.CORPUS_LABELS) {
  fs.writeFileSync(process.env.CORPUS_LABELS, JSON.stringify(Object.fromEntries(
    cases.map(([verdict, cause], i) => [id(i), { verdict, cause }])), null, 1) + '\n');
}
cases.forEach(([, , title, run], i) => test(`${id(i)} ${title}`, ({ page, heal }) => run(page)));   // heal: labels a page that looks down
