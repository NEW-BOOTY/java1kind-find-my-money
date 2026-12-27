# FIND MY MONEY™ — Customer Onboarding Guide

*Welcome to FIND MY MONEY™. This guide takes you from signup to your first actionable findings in under 15 minutes.*

*Copyright © Devin B. Royal. All Rights Reserved. | JAVA1KIND™*

---

## Step 1: Create Your Account (2 minutes)

Go to **https://findmoney.java1kind.xyz/register**

Enter:
- Your name
- Work email
- Password (10 characters minimum)
- Your company / organization name
- Base currency (USD, EUR, GBP, etc.)

Click **Create my account**. You'll land on your dashboard immediately. Your pilot begins with a 14-day free trial — no credit card required, and no payment is due during the trial.

---

## Step 2: Export Your Financial Data (5 minutes)

FIND MY MONEY reads CSV exports from any accounting software. Export what you have — even a partial dataset produces useful findings.

**What to export:**

| Entity | What it is | Priority |
|---|---|---|
| Invoices | Bills sent to customers | Essential |
| Payments | Money received | Essential |
| Expenses | Money paid out | High |
| Subscriptions | SaaS/recurring tools | High |
| Leads | Sales pipeline | Medium |
| Opportunities | Open quotes/deals | Medium |
| Contracts | Client contracts | Medium |

**From common accounting systems:**
- **QuickBooks**: Reports → Transaction List (export as CSV)
- **Xero**: Accounting → Reports → Account Transactions
- **FreshBooks**: Reports → Invoice Details (export)
- **Wave**: Reports → Invoices / Expenses (export)

---

## Step 3: Connect Your Data (3 minutes)

1. Click **Connections** in the navigation bar
2. Click **Add connection**
3. Select **CSV** as the source
4. Give it a name (e.g., "QuickBooks Invoices 2025")
5. Select the entity type (Invoice, Payment, etc.)
6. Paste your CSV content or upload the file
7. Click **Save**

Repeat for each entity type you have data for.

**Tip:** Start with invoices and payments. Those two files are enough for the most valuable findings.

---

## Step 4: Run FIND MONEY (30 seconds)

Go back to the **Dashboard**.

Click the **FIND MONEY** button.

The engine will:
1. Sync your connections
2. Normalize all records
3. Build your money graph
4. Run 15 profit detectors
5. Rank findings by expected value

Done. Your findings appear immediately.

---

## Step 5: Review Your Findings

Findings are ranked by priority score (expected value × confidence ÷ effort).

For each finding:
- **Title**: What the problem is and who it involves
- **Amount at stake**: The raw dollar amount in the underlying records
- **Expected value**: Amount × recovery assumption (conservative estimates)
- **Evidence confidence**: Low / Medium / High
- **Effort**: 1–3 (1 = one email; 3 = negotiation required)
- **Days to value**: How quickly you can act on this

Click **Show evidence** to see the exact source records behind each finding.

---

## Step 6: Take Action and Claim Results

When you act on a finding (make a call, send an email, cancel a subscription):

1. Click **Record claimed result** on the finding
2. Enter the amount you expect to recover
3. Add a note describing the action taken
4. Click **Save**

The result is now **unverified** — it doesn't count toward Verified Profit Created yet.

---

## Step 7: Verify Results

When the money actually arrives or the saving is confirmed:

1. Go to **Results** in the navigation
2. Find the claimed result
3. Click **Verify**
4. Enter an evidence note: "Bank statement 2025-03-15 ref ACH-9912 confirms receipt of $3,200"
5. Click **Verify**

The amount now counts toward **Verified Profit Created** — the only number that matters.

---

## Tips for Getting the Most Value

**Connect more data sources.** Each additional entity type unlocks more detectors. Subscriptions unlock unused SaaS and duplicate software detection. Leads unlock the missed-lead detector.

**Run FIND MONEY monthly.** New overdue invoices, new duplicate payments, and subscription changes appear over time.

**The numbers are estimates.** Recovery rate assumptions (55% for overdue invoices, 90% for duplicates, etc.) are starting points. Your actual recovery depends on your actions. That's why verification exists.

**Use the evidence.** When you call a customer about an overdue invoice, the evidence panel shows you exactly which invoices, amounts, and dates. Use it in the conversation.

---

## FAQ

**Do I need to give FIND MY MONEY access to my accounting software?**
No. You export CSV files and paste them in. The app never connects directly to your accounting system unless you configure an API connection.

**Is my data secure?**
Your imported records are stored so findings can be re-checked. Connector credentials and uploaded files are encrypted at rest. Database files are access-restricted. Data is encrypted in transit via HTTPS. Your data is accessible only to your account, and it's never shared with other users or third parties.

**What if a finding is wrong?**
Click **Dismiss** on the finding and it won't appear in future runs. The expected value will recalculate.

**Can I add team members?**
Yes — go to **Team** in the navigation and invite colleagues by email.

**How do I change my password or update my account?**
Go to **Account** in the navigation.

---

## Support

Email: **hello@java1kind.xyz**
Website: **https://findmoney.java1kind.xyz**

*Copyright © Devin B. Royal. All Rights Reserved.*
