-- FAKE example data at migration 0058 (one row or more in every table), used by test_schema_layout to prove that migration 0059
-- moves every row unchanged. Every name, number, email and id here is made up: phones +91 90000 xxxxx, emails at example.com.
-- The story: "Meera Sarees" in Jaipur sells on WhatsApp. Customer Priya bargains for a red Banarasi saree and buys it;
-- customer Arjun asks for 20 sarees for a wedding, so the AI hands the chat to the owner. The shop pays its monthly
-- invoice, gets the receipt by mail, opens a support ticket. A second shop, "Ganesh Mobiles", tried ChatDeal on the
-- simulator and is being deleted; the founder console handles that.
-- Id pattern (first block says the table): acc=accounts b1=business b2=team members c1=WhatsApp number
-- d1=product d2=variant d3=offer d4=picture e1=customer e2=conversation e3=message e4=turn e5=AI run e6=AI step
-- e7=timer f1=negotiation f2=deal f3=handoff f4=knowledge gap f5=learning 1a=invoice 1b=payment 5a=support ticket
-- 5b=attachment 0a=owner message 0c=config proposal c2=connect request c3=channel event ad=admin session.

-- ======================================================================== people (logins)
INSERT INTO accounts (id, phone, name, platform_role, status, language, created_at, last_login_at, signup_source) VALUES
 ('acc00000-0000-0000-0000-000000000001', '+919000000011', 'Meera Sharma (owner)',   NULL, 'active', 'hi', '2026-11-01 10:00+05:30', '2026-12-10 09:05+05:30', 'website'),
 ('acc00000-0000-0000-0000-000000000002', '+919000000012', 'Ravi Kumar (staff)',     NULL, 'active', 'en', '2026-11-02 11:00+05:30', '2026-12-09 18:00+05:30', 'invite'),
 ('acc00000-0000-0000-0000-000000000003', '+919000000013', 'Ganesh Rao (owner)',     NULL, 'active', 'en', '2026-11-20 12:00+05:30', '2026-11-21 12:00+05:30', 'website'),
 ('acc00000-0000-0000-0000-000000000009', '+919000000019', 'Founder (console admin)', 'operator', 'active', 'en', '2026-10-01 09:00+05:30', '2026-12-10 08:00+05:30', NULL);

-- ======================================================================== shops
INSERT INTO businesses (id, name, timezone, status, ai_enabled, plan, slug, billing_email, signup_source, profile, sales_settings, conversation_settings, onboarding, created_at) VALUES
 ('b1000000-0000-0000-0000-000000000001', 'Meera Sarees', 'Asia/Kolkata', 'active', true, 'growth', 'meera-sarees', 'accounts@meera-sarees.example.com', 'website',
  '{"city":"Jaipur","about":"Handloom and Banarasi silk sarees since 1998","hours":"10:00-20:00, closed Tuesday","payment":"UPI or bank transfer","delivery":"All India, 4-6 days"}',
  '{"goal":"close the sale","follow_up":true}', '{"languages":"reply in the customer''s language"}', '{"done":true}', '2026-11-01 10:05+05:30'),
 ('b1000000-0000-0000-0000-000000000002', 'Ganesh Mobiles', 'Asia/Kolkata', 'paused', false, 'starter', 'ganesh-mobiles', 'ganesh@ganesh-mobiles.example.com', 'website',
  '{"city":"Pune"}', '{}', '{}', '{"done":false}', '2026-11-20 12:05+05:30');

INSERT INTO business_keys (business_id, dek_wrapped) VALUES
 ('b1000000-0000-0000-0000-000000000001', '\x46414b452d4b4559'::bytea),
 ('b1000000-0000-0000-0000-000000000002', '\x46414b452d4b4559'::bytea);

INSERT INTO business_users (id, business_id, account_id, name, role, notify, last_inbound_at) VALUES
 ('b2000000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000001', 'acc00000-0000-0000-0000-000000000001', 'Meera', 'owner', true,  '2026-12-10 12:40+05:30'),
 ('b2000000-0000-0000-0000-000000000002', 'b1000000-0000-0000-0000-000000000001', 'acc00000-0000-0000-0000-000000000002', 'Ravi',  'staff', false, NULL),
 ('b2000000-0000-0000-0000-000000000003', 'b1000000-0000-0000-0000-000000000002', 'acc00000-0000-0000-0000-000000000003', 'Ganesh', 'owner', true, NULL);

-- ======================================================================== sign-in
INSERT INTO otp_deliveries (id, phone, language, code, status, expires_at, created_at, sent_at) VALUES
 ('0d000000-0000-0000-0000-000000000001', '+919000000011', 'hi', NULL, 'sent', '2026-12-10 09:10+05:30', '2026-12-10 09:04+05:30', '2026-12-10 09:04+05:30');
INSERT INTO otp_challenges (id, phone, code_hash, expires_at, attempts, consumed_at, ip) VALUES
 ('0e000000-0000-0000-0000-000000000001', '+919000000011', 'hmac:FAKEHASH', '2026-12-10 09:10+05:30', 1, '2026-12-10 09:05+05:30', '203.0.113.10');
INSERT INTO auth_sessions (id, account_id, business_id, family_id, refresh_hash, device_label, ip, created_at, last_used_at, expires_at) VALUES
 ('0f000000-0000-0000-0000-000000000001', 'acc00000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000001', '0f000000-0000-0000-0000-0000000000f1',
  'sha256:FAKEREFRESH', 'Chrome on Android', '203.0.113.10', '2026-12-10 09:05+05:30', '2026-12-10 12:41+05:30', '2027-01-09 09:05+05:30');
INSERT INTO rate_buckets (key, tokens) VALUES ('otp:+919000000011', 4);
INSERT INTO email_verifications (id, business_id, email, code_hash, attempts, expires_at, used_at, created_at) VALUES
 ('0b000000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000001', 'accounts@meera-sarees.example.com', 'hmac:FAKECODE', 1,
  '2026-11-01 10:20+05:30', '2026-11-01 10:08+05:30', '2026-11-01 10:06+05:30');

-- ======================================================================== WhatsApp numbers
INSERT INTO number_connect_requests (id, business_id, code, waba_id, phone_number_id, coexistence, status, created_at, finished_at) VALUES
 ('c2000000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000001', NULL, '200000000000001', '100000000000001', true, 'pending', '2026-11-01 10:30+05:30', NULL);
INSERT INTO whatsapp_numbers (id, business_id, channel, phone_number_id, waba_id, display_phone, verified_name, access_token_enc, coexistence, status, quality_rating, created_at) VALUES
 ('c1000000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000001', 'whatsapp_cloud', '100000000000001', '200000000000001', '+91 90000 00001', 'Meera Sarees', '\x46414b452d544f4b454e'::bytea, true, 'connected', 'green', '2026-11-01 10:31+05:30'),
 ('c1000000-0000-0000-0000-000000000002', 'b1000000-0000-0000-0000-000000000002', 'simulator', 'sim-100000000000002', 'sim-200000000000002', '+91 90000 00002', 'Ganesh Mobiles', NULL, false, 'connected', NULL, '2026-11-20 12:10+05:30');
UPDATE number_connect_requests SET status='done', number_id='c1000000-0000-0000-0000-000000000001', finished_at='2026-11-01 10:31+05:30'
 WHERE id='c2000000-0000-0000-0000-000000000001';

-- ======================================================================== catalogue
INSERT INTO products (id, business_id, name, description, category, attributes, active, kind) VALUES
 ('d1000000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000001', 'Banarasi silk saree', 'Pure silk, zari border, with blouse piece', 'Sarees', '{"fabric":"silk","length_m":6.3}', true, 'product'),
 ('d1000000-0000-0000-0000-000000000002', 'b1000000-0000-0000-0000-000000000001', 'Fall and pico', 'Fall stitching and pico edging for any saree', 'Services', '{}', true, 'service');
INSERT INTO product_variants (id, business_id, product_id, name, attributes, availability, stock_qty, is_default, active, duration_min) VALUES
 ('d2000000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000001', 'd1000000-0000-0000-0000-000000000001', 'Red', '{"colour":"red"}', 'in_stock', 6, true, true, NULL),
 ('d2000000-0000-0000-0000-000000000002', 'b1000000-0000-0000-0000-000000000001', 'd1000000-0000-0000-0000-000000000001', 'Bottle green', '{"colour":"green"}', 'limited', 2, false, true, NULL),
 ('d2000000-0000-0000-0000-000000000003', 'b1000000-0000-0000-0000-000000000001', 'd1000000-0000-0000-0000-000000000002', 'Standard', '{}', 'in_stock', NULL, true, true, 1440);
INSERT INTO pricing_policies (variant_id, business_id, disclosure, currency, list_price, range_min, range_max, negotiable, ai_may_negotiate, concession_steps, round_to) VALUES
 ('d2000000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000001', 'fixed', 'INR', 12500, NULL, NULL, true, true, 3, 100),
 ('d2000000-0000-0000-0000-000000000002', 'b1000000-0000-0000-0000-000000000001', 'starts_from', 'INR', 13500, NULL, NULL, false, false, 0, 100),
 ('d2000000-0000-0000-0000-000000000003', 'b1000000-0000-0000-0000-000000000001', 'fixed', 'INR', 350, NULL, NULL, false, false, 0, 10);
INSERT INTO price_floors (variant_id, business_id, floor_price) VALUES
 ('d2000000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000001', 10500);
INSERT INTO offers (id, business_id, variant_id, name, kind, value, free_item, conditions, starts_at, ends_at, may_cross_floor, active, category) VALUES
 ('d3000000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000001', NULL, 'Wedding season: free fall and pico', 'free_item', NULL, 'Fall and pico', '{"min_order_value":10000}', '2026-11-15 00:00+05:30', '2027-01-31 23:59+05:30', false, true, 'Sarees');
INSERT INTO media_images (id, business_id, product_id, storage, object_key, data, content_type, size_bytes, description, is_welcome, position, ai_description, ai_status, ai_model, ai_attempts, ai_fits_note, ai_unsuitable, ai_described_at) VALUES
 ('d4000000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000001', 'd1000000-0000-0000-0000-000000000001', 's3', 'b1000000/pictures/d4000000-0001.jpg', NULL, 'image/jpeg', 245000,
  'Red Banarasi, front drape', false, 1, 'A red silk saree with a wide gold zari border, draped on a mannequin.', 'done', 'example-vision-model', 1, true, false, '2026-11-02 10:00+05:30');
INSERT INTO style_examples (id, business_id, situation, customer_text, owner_reply, source) VALUES
 ('d5000000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000001', 'Customer asks for a lower price', 'Thoda kam karo na', 'Ji, aapke liye best price de rahe hain. Quality guaranteed hai 🙏', 'manual');

-- ======================================================================== customers and conversations
INSERT INTO customers (id, business_id, wa_id, name, profile, is_personal, opted_out, first_seen_at, last_seen_at) VALUES
 ('e1000000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000001', '919000000101', 'Priya', '{"city":"Delhi"}', false, false, '2026-12-10 11:58+05:30', '2026-12-10 12:20+05:30'),
 ('e1000000-0000-0000-0000-000000000002', 'b1000000-0000-0000-0000-000000000001', '919000000102', 'Arjun', '{}', false, false, '2026-12-10 12:30+05:30', '2026-12-10 12:42+05:30');
INSERT INTO conversations (id, business_id, customer_id, whatsapp_number_id, state, version, lead_stage, qualification, summary, last_inbound_at, last_outbound_at, last_owner_reply_at, ai_paused_until, ai_paused_reason, created_at) VALUES
 ('e2000000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000001', 'e1000000-0000-0000-0000-000000000001', 'c1000000-0000-0000-0000-000000000001', 'idle', 9, 'won',
  '{"occasion":"sister''s wedding","budget":"about 11000"}', 'Priya wanted a red Banarasi for her sister''s wedding; agreed at Rs 11,500 with free fall and pico; paying by UPI.', '2026-12-10 12:20+05:30', '2026-12-10 12:21+05:30', NULL, NULL, NULL, '2026-12-10 11:58+05:30'),
 ('e2000000-0000-0000-0000-000000000002', 'b1000000-0000-0000-0000-000000000001', 'e1000000-0000-0000-0000-000000000002', 'c1000000-0000-0000-0000-000000000001', 'idle', 4, 'negotiating',
  '{"quantity":20,"occasion":"wedding gifts"}', 'Arjun wants 20 sarees for wedding gifts; handed to Meera for a bulk price.', '2026-12-10 12:42+05:30', '2026-12-10 12:43+05:30', '2026-12-10 12:50+05:30', '2026-12-10 14:50+05:30', 'owner_replied', '2026-12-10 12:30+05:30');

-- the AI turns (one decision + reply each)
INSERT INTO turns (id, business_id, conversation_id, conversation_version, inbound_message_ids, status, decision, signals, model, prompt_versions, input_tokens, output_tokens, cost_micros, latency_ms, created_at, completed_at) VALUES
 ('e4000000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000001', 'e2000000-0000-0000-0000-000000000001', 5,
  ARRAY['e3000000-0000-0000-0000-000000000003']::uuid[], 'sent',
  '{"intent":"negotiate","variant":"Red","customer_offer":9000,"pricing_result":{"offer":11800,"step":1}}', '{"buying_signal":"strong"}',
  'example-chat-model', '{"reply":"v12"}', 3100, 120, 4200, 2300, '2026-12-10 12:05+05:30', '2026-12-10 12:05:03+05:30'),
 ('e4000000-0000-0000-0000-000000000002', 'b1000000-0000-0000-0000-000000000001', 'e2000000-0000-0000-0000-000000000002', 2,
  ARRAY['e3000000-0000-0000-0000-000000000010']::uuid[], 'sent',
  '{"intent":"bulk_order","handoff":"high_value"}', '{"order_value_estimate":250000}',
  'example-chat-model', '{"reply":"v12"}', 2800, 70, 3600, 1900, '2026-12-10 12:42+05:30', '2026-12-10 12:42:02+05:30');

INSERT INTO messages (id, business_id, conversation_id, turn_id, wa_message_id, direction, sender, kind, body, status, wa_timestamp, sent_at, delivered_at, read_at, created_at, sent_via) VALUES
 ('e3000000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000001', 'e2000000-0000-0000-0000-000000000001', NULL, 'wamid.FAKE001', 'in',  'customer', 'text', 'Hi, red Banarasi saree available hai?', 'received', '2026-12-10 11:58+05:30', NULL, NULL, NULL, '2026-12-10 11:58+05:30', 'api'),
 ('e3000000-0000-0000-0000-000000000002', 'b1000000-0000-0000-0000-000000000001', 'e2000000-0000-0000-0000-000000000001', NULL, 'wamid.FAKE002', 'out', 'ai', 'text', 'Ji haan! Red Banarasi silk, zari border ke saath, Rs 12,500. Photo bhej rahi hoon 🙂', 'read', NULL, '2026-12-10 11:58:20+05:30', '2026-12-10 11:58:21+05:30', '2026-12-10 11:59+05:30', '2026-12-10 11:58:18+05:30', 'api'),
 ('e3000000-0000-0000-0000-000000000003', 'b1000000-0000-0000-0000-000000000001', 'e2000000-0000-0000-0000-000000000001', NULL, 'wamid.FAKE003', 'in',  'customer', 'text', 'Bahut mehenga hai. 9000 mein doge?', 'received', '2026-12-10 12:05+05:30', NULL, NULL, NULL, '2026-12-10 12:05+05:30', 'api'),
 ('e3000000-0000-0000-0000-000000000004', 'b1000000-0000-0000-0000-000000000001', 'e2000000-0000-0000-0000-000000000001', 'e4000000-0000-0000-0000-000000000001', 'wamid.FAKE004', 'out', 'ai', 'text', '9000 mushkil hai ji, pure silk hai. Aapke liye 11,800 kar sakte hain.', 'read', NULL, '2026-12-10 12:05:03+05:30', '2026-12-10 12:05:04+05:30', '2026-12-10 12:06+05:30', '2026-12-10 12:05:02+05:30', 'api'),
 ('e3000000-0000-0000-0000-000000000005', 'b1000000-0000-0000-0000-000000000001', 'e2000000-0000-0000-0000-000000000001', NULL, 'wamid.FAKE005', 'in',  'customer', 'text', '11,500 final? Aur Dubai bhi bhejte ho?', 'received', '2026-12-10 12:15+05:30', NULL, NULL, NULL, '2026-12-10 12:15+05:30', 'api'),
 ('e3000000-0000-0000-0000-000000000006', 'b1000000-0000-0000-0000-000000000001', 'e2000000-0000-0000-0000-000000000001', NULL, 'wamid.FAKE006', 'out', 'ai', 'text', 'Done, 11,500 final 🙏 Fall-pico bhi free hai is season. Dubai shipping ke liye main Meera ji se pooch ke batati hoon.', 'read', NULL, '2026-12-10 12:15:04+05:30', '2026-12-10 12:15:05+05:30', '2026-12-10 12:16+05:30', '2026-12-10 12:15:03+05:30', 'api'),
 ('e3000000-0000-0000-0000-000000000007', 'b1000000-0000-0000-0000-000000000001', 'e2000000-0000-0000-0000-000000000001', NULL, 'wamid.FAKE007', 'in',  'customer', 'text', 'Ok le lungi. UPI kahan karun?', 'received', '2026-12-10 12:20+05:30', NULL, NULL, NULL, '2026-12-10 12:20+05:30', 'api'),
 ('e3000000-0000-0000-0000-000000000008', 'b1000000-0000-0000-0000-000000000001', 'e2000000-0000-0000-0000-000000000001', NULL, 'wamid.FAKE008', 'out', 'ai', 'text', 'UPI: meerasarees@exampleupi. Payment ke baad address bhej dijiye 😊', 'delivered', NULL, '2026-12-10 12:21+05:30', '2026-12-10 12:21:01+05:30', NULL, '2026-12-10 12:20:58+05:30', 'api'),
 ('e3000000-0000-0000-0000-000000000010', 'b1000000-0000-0000-0000-000000000001', 'e2000000-0000-0000-0000-000000000002', NULL, 'wamid.FAKE010', 'in',  'customer', 'text', 'Need 20 silk sarees for wedding gifts. Best price?', 'received', '2026-12-10 12:42+05:30', NULL, NULL, NULL, '2026-12-10 12:42+05:30', 'api'),
 ('e3000000-0000-0000-0000-000000000011', 'b1000000-0000-0000-0000-000000000001', 'e2000000-0000-0000-0000-000000000002', 'e4000000-0000-0000-0000-000000000002', 'wamid.FAKE011', 'out', 'ai', 'text', 'Wonderful! For 20 pieces Meera ji will give you a special price herself. She will message you shortly.', 'read', NULL, '2026-12-10 12:42:02+05:30', '2026-12-10 12:42:03+05:30', '2026-12-10 12:43+05:30', '2026-12-10 12:42:01+05:30', 'api'),
 ('e3000000-0000-0000-0000-000000000012', 'b1000000-0000-0000-0000-000000000001', 'e2000000-0000-0000-0000-000000000002', NULL, 'wamid.FAKE012', 'out', 'owner', 'text', 'Namaste Arjun ji, 20 pieces par Rs 10,800 each, free delivery. Colours aap choose kar lo.', 'read', NULL, '2026-12-10 12:50+05:30', '2026-12-10 12:50:01+05:30', '2026-12-10 12:51+05:30', '2026-12-10 12:50+05:30', 'business_app');
UPDATE messages SET answered = true WHERE id IN ('e3000000-0000-0000-0000-000000000001','e3000000-0000-0000-0000-000000000003','e3000000-0000-0000-0000-000000000005','e3000000-0000-0000-0000-000000000007','e3000000-0000-0000-0000-000000000010');

-- how the AI handled the turn
INSERT INTO agent_runs (id, business_id, conversation_id, trigger, trigger_detail, status, outcome, reason, turn_id, route, llm, first_inbound_at, started_at, finished_at) VALUES
 ('e5000000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000001', 'e2000000-0000-0000-0000-000000000001', 'turn_detection', '{"messages":1}', 'finished', 'replied', NULL,
  'e4000000-0000-0000-0000-000000000001', '{"route":"one_call"}', '{"calls":1}', '2026-12-10 12:05+05:30', '2026-12-10 12:05:01+05:30', '2026-12-10 12:05:03+05:30'),
 ('e5000000-0000-0000-0000-000000000002', 'b1000000-0000-0000-0000-000000000001', 'e2000000-0000-0000-0000-000000000002', 'turn_detection', '{"messages":1}', 'finished', 'replied', 'handed over: high value',
  'e4000000-0000-0000-0000-000000000002', '{"route":"one_call"}', '{"calls":1}', '2026-12-10 12:42+05:30', '2026-12-10 12:42:01+05:30', '2026-12-10 12:42:02+05:30');
INSERT INTO ai_steps (id, business_id, conversation_id, turn_id, run_outcome, seq, kind, stage, ok, model, prompt, input, output, reasoning, input_tokens, output_tokens, latency_ms, created_at) VALUES
 ('e6000000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000001', 'e2000000-0000-0000-0000-000000000001', 'e4000000-0000-0000-0000-000000000001', 'replied', 1, 'route', 'route', true, NULL, NULL, '{"text":"9000 mein doge?"}', '{"route":"one_call"}', NULL, NULL, NULL, 2, '2026-12-10 12:05:01+05:30'),
 ('e6000000-0000-0000-0000-000000000002', 'b1000000-0000-0000-0000-000000000001', 'e2000000-0000-0000-0000-000000000001', 'e4000000-0000-0000-0000-000000000001', 'replied', 2, 'model', 'reply', true, 'example-chat-model', 'reply v12', '{"customer_offer":9000}', '{"reply":"9000 mushkil hai ji... 11,800"}', 'Customer is price-sensitive but keen; pricing engine allows 11,800 as step 1.', 3100, 120, 2100, '2026-12-10 12:05:02+05:30'),
 ('e6000000-0000-0000-0000-000000000003', 'b1000000-0000-0000-0000-000000000001', 'e2000000-0000-0000-0000-000000000001', 'e4000000-0000-0000-0000-000000000001', 'replied', 3, 'checks', 'reply_checks', true, NULL, NULL, '{"price_said":11800}', '{"below_floor":false,"price_matches_engine":true}', NULL, NULL, NULL, 3, '2026-12-10 12:05:02+05:30');
INSERT INTO agent_timers (id, business_id, conversation_id, kind, due_at, status, reason, why, detail, created_at, fired_at, cancelled_at, cancel_reason) VALUES
 ('e7000000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000001', 'e2000000-0000-0000-0000-000000000001', 'follow_back', '2026-12-11 12:21+05:30', 'pending', 'payment_pending', 'Priya said she will pay by UPI; check back tomorrow if no payment proof arrives.', '{}', '2026-12-10 12:21+05:30', NULL, NULL, NULL),
 ('e7000000-0000-0000-0000-000000000002', 'b1000000-0000-0000-0000-000000000001', 'e2000000-0000-0000-0000-000000000002', 'takeover_check', '2026-12-10 14:50+05:30', 'pending', 'owner_replied', 'Meera replied herself; the AI stays quiet until this check.', '{}', '2026-12-10 12:50+05:30', NULL, NULL, NULL);

-- ======================================================================== pricing and deals
INSERT INTO negotiations (id, business_id, conversation_id, variant_id, quantity, current_offer, customer_best, step, held_below_floor, status, history) VALUES
 ('f1000000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000001', 'e2000000-0000-0000-0000-000000000001', 'd2000000-0000-0000-0000-000000000001', 1, 11500, 11500, 2, false, 'agreed',
  '[{"customer":9000,"we":11800},{"customer":11500,"we":11500}]');
INSERT INTO deals (id, business_id, conversation_id, kind, items, details, value, status, created_at, closed_at, closed_by) VALUES
 ('f2000000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000001', 'e2000000-0000-0000-0000-000000000001', 'order',
  '[{"variant_id":"d2000000-0000-0000-0000-000000000001","name":"Banarasi silk saree - Red","qty":1,"price":11500},{"name":"Fall and pico","qty":1,"price":0,"offer":"d3000000-0000-0000-0000-000000000001"}]',
  '{"payment":"UPI","deliver_to":"Delhi"}', 11500, 'won', '2026-12-10 12:20+05:30', '2026-12-10 13:30+05:30', 'b2000000-0000-0000-0000-000000000001');
INSERT INTO handoffs (id, business_id, conversation_id, reason, note, status, created_at, resolved_at, resolved_by) VALUES
 ('f3000000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000001', 'e2000000-0000-0000-0000-000000000002', 'high_value', 'Bulk order of 20 sarees (about Rs 2.5 lakh). Needs the owner''s price.', 'resolved',
  '2026-12-10 12:42+05:30', '2026-12-10 12:50+05:30', 'b2000000-0000-0000-0000-000000000001');
INSERT INTO knowledge_gaps (id, business_id, conversation_id, question, answer, status, created_at, answered_at) VALUES
 ('f4000000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000001', 'e2000000-0000-0000-0000-000000000001', 'Do you ship to Dubai?', 'Yes, by courier, 8-10 days, Rs 1,500 extra.', 'answered', '2026-12-10 12:15+05:30', '2026-12-10 13:00+05:30');
INSERT INTO learning_observations (id, business_id, conversation_id, customer_id, handoff_id, reason, customer_text, owner_text, source, context) VALUES
 ('f5000000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000001', 'e2000000-0000-0000-0000-000000000002', 'e1000000-0000-0000-0000-000000000002', 'f3000000-0000-0000-0000-000000000001', 'high_value',
  'Need 20 silk sarees for wedding gifts. Best price?', 'Namaste Arjun ji, 20 pieces par Rs 10,800 each, free delivery. Colours aap choose kar lo.', 'business_app', '{}');

-- ======================================================================== owner <-> assistant on WhatsApp, settings
INSERT INTO owner_messages (id, business_id, business_user_id, direction, kind, purpose, template_name, body, wa_message_id, status, created_at, sent_at, whatsapp_number_id, params, language) VALUES
 ('0a000000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000001', 'b2000000-0000-0000-0000-000000000001', 'in',  'text', 'setup', NULL, 'Fall pico ka rate 350 kar do', 'wamid.FAKE101', 'received', '2026-12-09 19:00+05:30', NULL, 'c1000000-0000-0000-0000-000000000001', '[]', 'hi'),
 ('0a000000-0000-0000-0000-000000000002', 'b1000000-0000-0000-0000-000000000001', 'b2000000-0000-0000-0000-000000000001', 'out', 'text', 'setup', NULL, 'Samjha: "Fall and pico" ab Rs 350. Sahi hai? (haan / nahi)', 'wamid.FAKE102', 'read', '2026-12-09 19:00:05+05:30', '2026-12-09 19:00:06+05:30', 'c1000000-0000-0000-0000-000000000001', '[]', 'hi'),
 ('0a000000-0000-0000-0000-000000000003', 'b1000000-0000-0000-0000-000000000001', 'b2000000-0000-0000-0000-000000000001', 'out', 'template', 'daily_summary', 'daily_summary_v1', NULL, 'wamid.FAKE103', 'delivered', '2026-12-10 21:00+05:30', '2026-12-10 21:00:02+05:30', 'c1000000-0000-0000-0000-000000000001', '{"chats":2,"won":1,"value":"Rs 11,500"}', 'hi');
INSERT INTO config_proposals (id, business_id, business_user_id, summary, changes, status, created_at, decided_at) VALUES
 ('0c000000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000001', 'b2000000-0000-0000-0000-000000000001', 'Fall and pico price: Rs 300 -> Rs 350',
  '[{"table":"pricing_policies","variant_id":"d2000000-0000-0000-0000-000000000003","list_price":{"from":300,"to":350}}]', 'applied', '2026-12-09 19:00:05+05:30', '2026-12-09 19:01+05:30');
INSERT INTO idempotency_keys (business_id, key, request_hash, status, response) VALUES
 ('b1000000-0000-0000-0000-000000000001', 'web-7f3a-deal-close', 'sha256:FAKE', 200, '{"deal":"f2000000-0000-0000-0000-000000000001","status":"won"}');

-- ======================================================================== channel plumbing (Meta webhook -> event -> queue)
INSERT INTO webhook_events (id, received_at, source, signature_valid, payload, processed_at, signature) OVERRIDING SYSTEM VALUE VALUES
 (1, '2026-12-10 12:05+05:30', 'whatsapp_cloud', true, '{"object":"whatsapp_business_account","entry":[{"id":"200000000000001","changes":[{"field":"messages","value":{"messages":[{"id":"wamid.FAKE003","from":"919000000101","text":{"body":"Bahut mehenga hai. 9000 mein doge?"}}]}}]}]}',
  '2026-12-10 12:05:00.2+05:30', 'sha256=FAKE');
INSERT INTO channel_events (id, business_id, number_id, webhook_event_id, ordinal, kind, event, status, created_at, handled_at) VALUES
 ('c3000000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000001', 'c1000000-0000-0000-0000-000000000001', 1, 0, 'inbound', '{"wa_message_id":"wamid.FAKE003","from":"919000000101"}', 'done', '2026-12-10 12:05:00.1+05:30', '2026-12-10 12:05:00.2+05:30');
INSERT INTO outbox (id, business_id, event_type, schema_version, ordering_key, entity_key, entity_version, payload, occurred_at, published_at) VALUES
 ('0e100000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000001', 'message.received', 1, 'conv:e2000000-0000-0000-0000-000000000001', 'conv:e2000000-0000-0000-0000-000000000001', 5,
  '{"message_id":"e3000000-0000-0000-0000-000000000003"}', '2026-12-10 12:05:00.2+05:30', '2026-12-10 12:05:00.3+05:30'),
 ('0e100000-0000-0000-0000-000000000002', 'b1000000-0000-0000-0000-000000000001', 'deal.won', 1, 'deal:f2000000-0000-0000-0000-000000000001', 'deal:f2000000-0000-0000-0000-000000000001', 1,
  '{"deal_id":"f2000000-0000-0000-0000-000000000001","value":11500}', '2026-12-10 13:30+05:30', '2026-12-10 13:30:01+05:30');
INSERT INTO jobs (id, queue, kind, business_id, ordering_key, entity_key, entity_version, dedupe_key, payload, run_at, status, attempts, max_attempts, created_at, finished_at) OVERRIDING SYSTEM VALUE VALUES
 (1, 'agent', 'conversation.turn', 'b1000000-0000-0000-0000-000000000001', 'conv:e2000000-0000-0000-0000-000000000001', 'conv:e2000000-0000-0000-0000-000000000001', 5, 'turn:e2000000-0001:v5',
  '{"conversation_id":"e2000000-0000-0000-0000-000000000001"}', '2026-12-10 12:05:00.3+05:30', 'done', 1, 5, '2026-12-10 12:05:00.3+05:30', '2026-12-10 12:05:03+05:30');

-- ======================================================================== billing
INSERT INTO subscriptions (business_id, plan, status, billing_interval, trial_ends_at, current_period_start, current_period_end, cancel_at_period_end) VALUES
 ('b1000000-0000-0000-0000-000000000001', 'growth', 'active', 'month', '2026-11-15 10:05+05:30', '2026-12-01 00:00+05:30', '2027-01-01 00:00+05:30', false),
 ('b1000000-0000-0000-0000-000000000002', 'starter', 'trialing', 'month', '2026-12-04 12:05+05:30', NULL, NULL, false);
INSERT INTO invoices (id, business_id, number, status, plan, billing_interval, period_start, period_end, lines, subtotal_paise, gst_paise, total_paise, currency, issued_at, due_at, paid_at, pdf_key, pdf_status, pdf_stored_at) VALUES
 ('1a000000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000001', 'CD-2026-000001', 'paid', 'growth', 'month', '2026-12-01 00:00+05:30', '2027-01-01 00:00+05:30',
  '[{"description":"Growth plan, December 2026","amount_paise":249900}]', 249900, 44982, 294882, 'INR', '2026-12-01 00:05+05:30', '2026-12-08 00:00+05:30', '2026-12-02 10:00+05:30',
  'invoices/b1000000/CD-2026-000001.pdf', 'stored', '2026-12-02 10:01+05:30');
INSERT INTO payments (id, business_id, invoice_id, provider, provider_ref, amount_paise, status, created_at) VALUES
 ('1b000000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000001', '1a000000-0000-0000-0000-000000000001', 'razorpay', 'pay_FAKE0001', 294882, 'succeeded', '2026-12-02 10:00+05:30');
INSERT INTO usage_notices (business_id, period_start, threshold, used, cap) VALUES
 ('b1000000-0000-0000-0000-000000000001', '2026-12-01 00:00+05:30', 80, 1600, 2000);
INSERT INTO mail_outbox (id, business_id, template, purpose, data, dedupe_key, status, attempts, provider_ref, created_at, sent_at) OVERRIDING SYSTEM VALUE VALUES
 (1, 'b1000000-0000-0000-0000-000000000001', 'payment_received', 'billing', '{"invoice":"CD-2026-000001","total":"Rs 2,948.82","to":"accounts@meera-sarees.example.com"}',
  'payment:1b000000-0000-0000-0000-000000000001', 'sent', 1, 'ses-FAKE-0001', '2026-12-02 10:00+05:30', '2026-12-02 10:00:05+05:30');

-- ======================================================================== support
INSERT INTO support_tickets (id, business_id, number, opened_by, subject, category, status, created_at, updated_at) OVERRIDING SYSTEM VALUE VALUES
 ('5a000000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000001', 1, 'acc00000-0000-0000-0000-000000000001', 'Invoice PDF shows old address', 'billing', 'answered', '2026-12-03 11:00+05:30', '2026-12-03 15:00+05:30');
INSERT INTO support_messages (id, business_id, ticket_id, author, author_account, body, created_at) OVERRIDING SYSTEM VALUE VALUES
 (1, 'b1000000-0000-0000-0000-000000000001', '5a000000-0000-0000-0000-000000000001', 'shop', 'acc00000-0000-0000-0000-000000000001', 'Our invoice shows the old shop address. Screenshot attached.', '2026-12-03 11:00+05:30'),
 (2, 'b1000000-0000-0000-0000-000000000001', '5a000000-0000-0000-0000-000000000001', 'support', 'acc00000-0000-0000-0000-000000000009', 'Thanks Meera ji, fixed. The next invoice will show the new address.', '2026-12-03 15:00+05:30');
INSERT INTO support_attachments (id, business_id, ticket_id, message_id, content_type, size_bytes, data) VALUES
 ('5b000000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000001', '5a000000-0000-0000-0000-000000000001', 1, 'image/png', 8, '\x89504e470d0a1a0a'::bytea);

-- ======================================================================== shop audit trail
INSERT INTO audit_log (business_id, actor_account_id, actor_label, action, entity, entity_id, detail, created_at) VALUES
 ('b1000000-0000-0000-0000-000000000001', 'acc00000-0000-0000-0000-000000000001', 'Meera (owner)', 'price.update', 'pricing_policies', 'd2000000-0000-0000-0000-000000000003', '{"list_price":{"from":300,"to":350}}', '2026-12-09 19:01+05:30'),
 ('b1000000-0000-0000-0000-000000000001', 'acc00000-0000-0000-0000-000000000001', 'Meera (owner)', 'deal.close', 'deals', 'f2000000-0000-0000-0000-000000000001', '{"status":"won"}', '2026-12-10 13:30+05:30'),
 ('b1000000-0000-0000-0000-000000000001', 'acc00000-0000-0000-0000-000000000009', 'ChatDeal support', 'break_glass.read', 'conversations', 'e2000000-0000-0000-0000-000000000002', '{"reason":"Owner asked us to check a handed-over chat"}', '2026-12-10 16:00+05:30');

-- ======================================================================== founder console and platform
INSERT INTO admin_credentials (account_id, totp_secret_enc, enrolled_at, slot, username, failed_attempts, last_login_at, last_login_ip) VALUES
 ('acc00000-0000-0000-0000-000000000009', '\x46414b452d544f5450'::bytea, '2026-10-01 09:10+05:30', 1, 'founder', 0, '2026-12-10 08:00+05:30', '198.51.100.7');
INSERT INTO admin_sessions (id, account_id, stage, ip, created_at, expires_at, user_agent, device_label, risk, method, last_seen_at) VALUES
 ('ad000000-0000-0000-0000-000000000001', 'acc00000-0000-0000-0000-000000000009', 'session', '198.51.100.7', '2026-12-10 08:00+05:30', '2026-12-10 20:00+05:30', 'Mozilla/5.0 (example)', 'Founder laptop', 'routine', 'totp', '2026-12-10 16:05+05:30');
INSERT INTO admin_email_codes (account_id, ticket_id, code_hash, expires_at, attempts, used_at, created_at) VALUES
 ('acc00000-0000-0000-0000-000000000009', 'ad000000-0000-0000-0000-000000000001', 'hmac:FAKE', '2026-12-10 08:10+05:30', 1, '2026-12-10 08:01+05:30', '2026-12-10 08:00+05:30');
INSERT INTO break_glass_grants (id, business_id, account_id, reason, created_at, expires_at, ended_at) VALUES
 ('bb000000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000001', 'acc00000-0000-0000-0000-000000000009', 'Owner asked us to check a handed-over chat (ticket 1)', '2026-12-10 15:55+05:30', '2026-12-10 16:55+05:30', '2026-12-10 16:10+05:30');
INSERT INTO platform_audit_log (actor_account_id, actor_label, action, business_id, detail, created_at) VALUES
 ('acc00000-0000-0000-0000-000000000009', 'founder', 'break_glass.open', 'b1000000-0000-0000-0000-000000000001', '{"grant":"bb000000-0000-0000-0000-000000000001"}', '2026-12-10 15:55+05:30'),
 ('acc00000-0000-0000-0000-000000000009', 'founder', 'business.delete_requested', 'b1000000-0000-0000-0000-000000000002', '{"approval":"de000000-0000-0000-0000-000000000001"}', '2026-12-10 16:20+05:30');
INSERT INTO operator_alerts (business_id, severity, kind, message, detail, created_at, resolved_at, notified_at, notify_attempts, dedup_key, occurrences, last_seen_at) VALUES
 ('b1000000-0000-0000-0000-000000000001', 'medium', 'usage_80', 'Meera Sarees used 80% of this month''s AI conversations', '{"used":1600,"cap":2000}', '2026-12-10 11:00+05:30', NULL, '2026-12-10 11:00:05+05:30', 1, 'usage_80:b1000000:2026-12', 1, '2026-12-10 11:00+05:30');
INSERT INTO alert_deliveries (alert_id, kind, severity, sink, ok, provider_ref, items, created_at)
 SELECT id, 'alert', 'medium', 'email', true, 'ses-FAKE-0002', 1, '2026-12-10 11:00:05+05:30' FROM operator_alerts WHERE dedup_key = 'usage_80:b1000000:2026-12';
INSERT INTO deletion_requests (business_id, requested_by, requested_at, purge_after, ai_was_enabled, renews_was) VALUES
 ('b1000000-0000-0000-0000-000000000002', 'acc00000-0000-0000-0000-000000000003', '2026-12-05 10:00+05:30', '2027-02-03 10:00+05:30', true, false);
INSERT INTO business_deletion_approvals (id, business_id, business_name, reason, money, asked_by, asked_by_username, asked_at, expires_at, status) VALUES
 ('de000000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000002', 'Ganesh Mobiles', 'Owner asked to close the account after the trial', '{"open_invoices":0,"paid_total_paise":0}',
  'acc00000-0000-0000-0000-000000000009', 'founder', '2026-12-10 16:20+05:30', '2026-12-17 16:20+05:30', 'pending');
INSERT INTO heartbeats (unit, role, instance, started_at, last_seen_at) VALUES
 ('web', 'api', 'web-1', '2026-12-10 06:00+05:30', '2026-12-10 16:30+05:30'),
 ('worker', 'agent', 'worker-1', '2026-12-10 06:00+05:30', '2026-12-10 16:30+05:30');
INSERT INTO sim_messages (phone, business_phone, direction, kind, body, wa_message_id, status, typing, created_at) VALUES
 ('+919000000201', '+91 90000 00002', 'from_user', 'text', 'Do you have the latest phone in stock?', 'sim.FAKE001', 'received', false, '2026-11-21 12:00+05:30');
