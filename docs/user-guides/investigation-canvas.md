# Investigation Canvas

The Investigation Canvas renders an evidence-backed artifact for a question such
as attendance patterns, assessment moderation, clinic handoffs, finance or
admissions.

- **What you see:** summary answer, evidence citations, caveats, data-quality
  grade, KPI tiles and simple charts (driver/trend/funnel), plus any approval
  cards as read-only.
- **What you can do:** list existing investigations, create a new one from an
  available dataset, subscribe for updates, and export JSON or HTML. HTML export
  escapes content.
- **Honesty:** the canvas renders only data supplied by the connected backend.
  When no dataset is configured for the school it refuses plainly and explains
  what is needed; it never fabricates a chart or mark.
- **Safety:** no write action is available from the canvas; proposed actions
  must go through the Gate approvals surface.
