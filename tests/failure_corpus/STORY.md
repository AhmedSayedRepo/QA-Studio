# Story: buy from the shop

What the demo shop (`site.js`) must do when nothing is broken. A test that
expects anything else is wrong; a page that does anything else has a bug.

- The page title is "Shop". It lists Pen, Bag and Cup, in that order, 10 USD each.
- "Add" puts one item in the cart: the count goes up by one, the total by 10 USD.
- "Pay" is disabled while the cart is empty. Paying shows "Order confirmed".
- Coupon SAVE5 takes 5 USD off.
- An email that is empty or has no @ shows "Enter a valid email".
- "Help" opens the help page. "Terms" opens a window that "Close" closes.
- Reports can take up to 4 seconds to load.
- A redesign may rename or move controls, as long as all of the above still works.
