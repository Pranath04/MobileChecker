# Phone Checker

A local website that finds phones in India matching [docs/phone-specifications.md](docs/phone-specifications.md), watches their prices and alerts on drops. It needs only Python, with nothing else to install.

## Run it on the phone (Termux)

```
pkg install python git
git clone https://github.com/Pranath04/MobileChecker
cd MobileChecker
python app.py
```

Open **http://localhost:5000** in the phone's browser. Stop it with Ctrl+C.

- The first search reads about 280 phones slowly, so it takes around 15 minutes. You can use the site meanwhile. Later searches are much shorter.
- Prices are only checked while it is running. To keep it going in the background, run `termux-wake-lock` first.
- For phone notifications, install the Termux:API app and run `pkg install termux-api`. Without it, alerts still show on the Alerts tab.

## What it does

- **Buy**: phones in stock that pass every must-have rule, best first. Below that, phones where something is not confirmed.
- **Watch**: phones waiting for a price drop, and the sale dates.
- **Upcoming**: phones not on sale yet, and launch news.
- **Compare**: specs side by side.
- **Alerts**: price drops, new matches and launch days.

Every rule is pass, fail or **not confirmed**. A missing spec is never guessed. Each spec links to where it came from, and you can correct it under Details, Edit specs.

## Import a phone

On the Buy tab, paste a link from **Amazon, Flipkart or 91mobiles**. The whole message from an app's Share button works too.

| Site | What a link gives |
|---|---|
| Flipkart | Price, stock and about 10 specs |
| Amazon | Price, stock, RAM, storage, and the processor and battery if they are in the title |
| 91mobiles | It usually refuses automatic visits, so paste the page text instead |

If a page cannot be read, the form asks for its text: open the page, Select all, Copy, then paste. Pasted text gives specs only, so add the price under Details. Remaining gaps are filled from Smartprix when the search already knows the phone. Specs you already have are never overwritten.

## Where the data comes from

| Source | Used for |
|---|---|
| Amazon.in, Flipkart | Price and stock of linked phones, and imports |
| 91mobiles | Imports only. It is never visited in the background |
| Smartprix | Finding new phones, their specs, price and stock |
| GSMArena | Launch news |

Sites sometimes refuse automatic visits, Amazon most of all. The last known price then stays with its date, and the reason is shown. Stock older than 72 hours counts as not confirmed. You can also type in a price by hand.

## Changing things

- Check times and sale dates: `data/config.json`
- Rules, brands and score weights: `rules.py`
- Your saved data: `data/phones.db`. Delete it to start again from `data/seed_phones.json`.

Run the tests with `python -m unittest discover -s tests`.
