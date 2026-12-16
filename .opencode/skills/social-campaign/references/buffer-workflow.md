# Buffer draft workflow (MCP: `buffer`)

Organization is resolved per run — never hardcode IDs across sessions.

1. `get_account` → take `organizations[0].organizationId` and note the name.
2. `list_channels({ organizationId })` → map `service` → `id`
   (`twitter`, `linkedin`, `instagram`).
3. Upload each image/video:
   ```js
   const reg = await tools.buffer.upload_asset({
     organizationId, file: { name: "reel.mp4", size: 817346 }   // exact bytes
   });
   // reg.upload.url is a presigned PUT — upload the bytes verbatim:
   ```
   ```bash
   curl -sS -o /dev/null -w "%{http_code}" \
     -H "Content-Type: video/mp4" -T social/reel/out/veylora-reel.mp4 "$PUT_URL"
   ```
   `200` = uploaded. Then `list_assets({ organizationId, ids })` until every
   asset is `status: "ready"`.
4. Create drafts:
   ```js
   await tools.buffer.create_post({
     channelId, schedulingType: "automatic", mode: "addToQueue",
     saveToDraft: true,                    // mandatory
     text,
     assets: [{ image: { id, metadata: { altText } } }],
     metadata: { instagram: { type: "post", shouldShareToFeed: false } }
     // video + reel:  assets: [{ video: { id } }],
     //                metadata: { instagram: { type: "reel", shouldShareToFeed: true } }
   });
   ```
5. Verify: `list_posts({ organizationId, status: ["draft"], first: 20 })`.
   Report each draft's `id`, `status`, asset count.

## Notes

- Max asset 100 MB; the reel is well under.
- Alt text is required for accessibility — one sentence per slide.
- Editing a draft can attach a queue `dueAt` while status stays `draft`.
  Tell the user to confirm in the Buffer UI that nothing is armed.
- Rate limit is shared per client across all Buffer calls; batch sparingly.
