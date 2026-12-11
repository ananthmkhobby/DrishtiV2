# WhatsApp with the Twilio sandbox

The parent's first WhatsApp message unlocks their tablet. Twilio's WhatsApp **sandbox** lets you try this for free with no
business approval. Twilio posts every incoming message to our API, and our answer goes back in that same response.

```
parent's phone ──► Twilio sandbox number ──► POST https://<public-host>/v1/whatsapp/twilio ──► our API
                                                                   ◄── <Response><Message>You're all set…</Message></Response>
```

## 1. Twilio side (once)

1. Create a Twilio account and open **Messaging → Try it out → Send a WhatsApp message** (the sandbox page).
2. Note the sandbox number (usually **+1 415 523 8886**) and your two-word join phrase, for example `join happy-tiger`.
3. From **Account → API keys & tokens** copy your **Auth Token** (it signs the webhook; keep it secret).
4. Every phone that will test must first send the join phrase to the sandbox number. Twilio answers "you are all set"
   and does **not** pass that message to us. The parent then sends **Hi**, and that is the message that unlocks the tablet.
   (Sandbox sessions expire after 72 hours of silence: send the join phrase again.)

## 2. Expose the API

The backend listens on port 8001. Open a tunnel (either one):

```bash
ngrok http 8001
```

```bash
cloudflared tunnel --url http://localhost:8001
```

Copy the `https://…` address it prints. The webhook address is that, plus `/v1/whatsapp/twilio`.
A free ngrok address changes every time the tunnel restarts, so repeat steps 3 and 4 then.

**Careful: the tunnel exposes your whole local API to the internet.** Everything except sign-up and the webhooks needs a
login, and the "simulate WhatsApp" shortcut refuses anything that arrives through a tunnel. Close the tunnel when you are done.

## 3. Tell the backend

In `backend/.env`:

```
WHATSAPP_NUMBER=14155238886
WHATSAPP_PREFILL=join happy-tiger
TWILIO_AUTH_TOKEN=<your auth token>
TWILIO_WEBHOOK_URL=https://<your-tunnel-host>/v1/whatsapp/twilio
```

Restart the backend. `WHATSAPP_NUMBER` is digits only, no `+`. `WHATSAPP_PREFILL` makes the "Open WhatsApp" button on the
register and tablet screens start the chat with the join phrase.

## 4. Tell Twilio

On the sandbox page, **Sandbox settings → When a message comes in**: paste the same webhook address, method **POST**, Save.

## 5. Try it

1. Register a family at `/register` with **your own WhatsApp number**, and type the code on the tablet.
2. On your phone, tap **Open WhatsApp** (or message the sandbox number yourself) and send the join phrase.
3. Send **Hi**. You should get "Hi <name>! You're all set." and the tablet moves on by itself within a few seconds.

## If it does not work

| You see | Likely cause |
|---|---|
| Twilio debugger shows **403** | `TWILIO_AUTH_TOKEN` is wrong, or `TWILIO_WEBHOOK_URL` is not exactly what is in the Twilio console (check `https`, the host and the path). |
| Reply says "couldn't find a Drishti registration" | The number on WhatsApp differs from the number typed at registration. Registration stores digits with country code. |
| Nothing arrives at all | Tunnel closed or address changed; or the phone has not sent the join phrase (or it expired). |
| Reply arrives but the tablet stays locked | Another family registered with that phone, or the tablet is polling a different backend. |
