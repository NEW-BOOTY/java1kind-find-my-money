# FIND MY MONEY™ — Demonstration Script
## 20-Minute Live Demo Guide

*Copyright © Devin B. Royal. All Rights Reserved. | JAVA1KIND™*

---

## Pre-Demo Setup (5 minutes before)

1. Open https://findmoney.java1kind.xyz in a browser — have demo credentials ready
   - Email: demo@java1kind.local | Password: demo-password-123
2. Have a second tab open at /login to show the registration flow
3. Know your numbers: demo org shows **17 findings**, **NOK 83,591 expected value**
4. Have the one-pager open on your second screen

---

## Opening — The Problem (2 minutes)

> "Let me ask you something. When did you last look at whether you have invoices that are 90 days past due right now? Or whether you've accidentally paid the same vendor twice in the last month? Or which software subscriptions your team stopped using?
>
> Most businesses know this is happening. Nobody has time to find it. That's what FIND MY MONEY does."

---

## Show the Login & Registration (2 minutes)

- Navigate to https://findmoney.java1kind.xyz
- Show the login page: *"Customers sign up here — takes 2 minutes, nothing to install"*
- Click "Create an account" — show the registration form
- Come back to login, sign in as demo

---

## The Dashboard — Empty State (1 minute)

- Point to the **Connections** link: *"This is where you connect your data. We support CSV exports from any accounting software — QuickBooks, Xero, FreshBooks, anything."*
- Point to **FIND MONEY** button: *"Once your data is connected, this is the whole workflow. One button."*

---

## The Demo Org — Pre-Loaded Data (1 minute)

*"I've already loaded a year of financial data for a demo organization — invoices, payments, expenses, subscriptions, leads, and contracts. Let me show you what happens when we run the analysis."*

- Switch to the demo org (already loaded)
- Show the 6 metric tiles — all populated
- Point out: **NOK 83,591 in expected value** across 17 findings

---

## Walk Through the Top 3 Findings (8 minutes)

### Finding 1: Churn Risk
*"The highest-priority finding: a customer with an established revenue history who has gone silent. NOK 38,603 at stake — annualized revenue from a customer who stopped buying. The engine calculated this from their invoice history, measured the gap, and flagged it."*

- Click **Show evidence** — show the actual invoice records
- *"These are the exact source records behind the finding. Not a guess — the math is right there."*

### Finding 2: Unused SaaS
*"NOK 8,640 a year on a CRM that nobody has touched in 120 days. The subscription data shows 5 seats, 0 active users. The engine flagged it and calculated the annual waste."*

- Show the evidence: last_used_days_ago, seat count
- *"You'd cancel this today. It takes 10 seconds to act on."*

### Finding 3: Duplicate Subscription Category
*"Two communication tools — ChatPro and TeamChat — both active, same category. NOK 2,100 in annual redundancy. Pick one and cancel the other."*

---

## Show the Claim → Verify Workflow (3 minutes)

- *"Here's what makes this different from a report. When you take action on a finding, you record it."*
- Click **Record claimed result** on a finding
- Enter an amount and note: *"I called the customer, they committed to paying next week"*
- *"This goes into 'Claimed, unverified.' It doesn't count as profit until you confirm it happened."*
- Navigate to **Results**
- *"When the money actually arrives — bank statement, payment confirmation — you verify it with evidence. Only verified amounts count toward Verified Profit Created. That's the KPI. No inflated numbers, no credit for things that didn't happen."*

---

## Close (2 minutes)

> "That's 20 minutes. In a real engagement you'd connect your actual data — a CSV export from whatever you use — and you'd have your own findings in under 5 minutes.
>
> The pilot is $197 a month, after a 14-day free trial, no credit card required. You cancel anytime. After the 90-day pilot it continues at $197/month unless cancelled, and any price change is announced 30 days in advance. The promise is simple: if FIND MY MONEY doesn't show you at least $197 in actionable findings in your first run, your first paid month is free.
>
> Any questions?"

---

## Objection Handling

**"We already have a bookkeeper / accountant."**
> "Great — this isn't a replacement for your bookkeeper. It's analysis they don't have time to do. Connect the same data they already maintain."

**"Our data is sensitive."**
> "It never leaves your deployment. The app runs on your infrastructure, data stays in your database, and connectors are read-only — we can't write back to your systems. The audit log records every access."

**"What if the findings are wrong?"**
> "Every finding comes with the source records behind it. If a finding is wrong, you'll see why and dismiss it. We validated against a 12-month dataset — 92.3% precision. But you verify with your own evidence before anything counts."

**"$197 seems like a lot."**
> "One recovered overdue invoice typically pays for a year. Most customers find their first actionable item in the first run. If your first run doesn't show at least $197 in actionable findings, your first paid month is free — and you can cancel anytime."

**"Can it connect to [specific system]?"**
> "If you can export a CSV from it, yes — today. Direct API connections for QuickBooks, Stripe, and HubSpot are in the connector framework and can be activated with your credentials."

---

*Copyright © Devin B. Royal. All Rights Reserved.*
