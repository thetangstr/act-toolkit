# Platform facts: connecting an unlisted business in ChatGPT, Claude, Gemini and Muse

**Date of original research:** 2026-11-22. The Gemini Tasks addendum records its own read date.
**Researched by:** model `claude-fable-5-2`.

## Method

- Pages were fetched directly (HTTP GET, then HTML stripped to text) and the statements were taken from that text and are paraphrased here. Search results were used only to find URLs.
- Each item carries one of three marks:
  - **Published**: the maker's own page says it. The wording here is our paraphrase; the source link is beside it.
  - **Third-party**: someone other than the maker says it. Treat as a claim.
  - **Not found**: I looked in the pages listed and found nothing. This is not evidence that the thing is absent.
- "Date" is the date the page states for itself. "undated" means the page shows none. Help-centre pages that show a relative age ("Updated: 26 days ago") are given as shown, as read on 2026-11-22.

## Limits

- Nothing here was tested in a live account. Every statement is what a page says, not what the product does.
- Help centres change often; several pages were edited in the week before this research.
- Only English, US-facing pages were read.
- Two Meta pages (`muse.ai/terms`, Meta Help Center articles) returned an error to a plain request and loaded only with browser-like request headers. Their text was then read in full.
- Not read: OpenAI's "Plugins in ChatGPT and Codex" and "Managing app permissions in ChatGPT" help articles (linked from pages I read, URLs not located), Meta's "setting up approvals" help article, the Personal Agent Protocol specification itself, and Google's Connected Apps "Troubleshoot your registration" page.

---

## 1. ChatGPT (OpenAI), including ChatGPT Dots

Naming note. OpenAI's pages now call a connection a **plugin** or an **app**; older pages say **connector** and **Developer Mode**. The help page says the current Plugins experience lets you add a custom MCP server from Plugins itself. Developer Mode no longer has to be turned on first.

### 1.1 Adding an unlisted business

**Published — steps.** The developer guide lists six steps. (1) Open ChatGPT Plugins. (2) Click the plus button and choose **Add custom MCP server**. (3) Give it a name and, if you like, a description. Under **Connection**, either type the **Server URL** or pick **Tunnel** to use a Secure MCP Tunnel. (4) Set up authentication for the server. (5) Read the risk warning and click **I understand and want to continue**. (6) Click **Create as a plugin**. Afterwards the plugin shows up among your personal plugins, or in the workspace where it was made. It has to be installed before it can be used in a conversation.
Source: https://developers.openai.com/api/docs/guides/custom-mcp-server (undated).

**Published — web only for adding.** The same page's **Access:** line says ChatGPT must be used on the web. The help centre is asked whether custom MCP servers can be connected on mobile, and answers no: it is web only.
Source: https://help.openai.com/en/articles/12584461-connecting-custom-mcp-servers-in-chatgpt ("Updated: 26 days ago").

**Published — plans. The two OpenAI pages do not agree; both are shown.**
- Help centre: it says Business and Enterprise/Edu customers on ChatGPT web get both full MCP support and connections to custom MCP servers. It also says Pro users may build apps with the Apps SDK. Full MCP is, for now, limited to Business and Enterprise/Edu users. Pro users may add custom MCP servers, with read/fetch permissions.
- Developer docs (no plan list): they describe adding an MCP server to ChatGPT in the form of a plugin, and say ChatGPT can use both read tools and write tools from the server. The quickstart says it builds a personal plugin from an MCP server connection, and that you then call the plugin's tool in ChatGPT Work on the web (https://developers.openai.com/plugins/quickstart, undated).

**Not found — Free, Go and Plus.** No page I read says whether Free, Go or Plus accounts can add a custom MCP server.

**Published — regions.** The help centre page above asks whether there are geographic restrictions and answers no. This is in the Business/Enterprise FAQ.

**Published — admin control.** For Business plans, the help centre says only admins and owners may create plugins for custom MCP servers in a Business workspace and publish them. For Enterprise/Edu plans, it says admins can give chosen members the right to set up connections to custom MCP servers, using role-based access control (RBAC). The permission is named **Create plugins with MCPs**. (help centre page above)

**Published — using it in a chat.** The developer docs say to type `@` in the prompt box and pick your installed plugin. The help centre says a chosen app covers only the message it is picked for, not the whole conversation.

**Not found.** A limit on the number of custom connections. Whether a custom plugin added on web can then be used in the iOS, Android or desktop apps.

### 1.2 Technical requirements

**Published — transport.** The developer docs name SSE and streaming HTTP as the supported MCP protocols. The test guide asks for a public HTTPS endpoint that speaks streamable HTTP, usually served at `/mcp` (https://developers.openai.com/plugins/deploy/connect-chatgpt, undated).

**Published — local servers.** The help centre says ChatGPT cannot reach a local MCP server directly, because it connects to remote MCP servers. It names a **Secure MCP Tunnel** as the alternative. (help centre)

**Published — authorization.** The auth page says an MCP server that needs authentication should follow the MCP authorization spec with an OAuth 2.1 flow (the link is to the 2025-11-25 revision). It lists what supported clients use: PKCE, predefined OAuth clients, dynamic client registration (DCR) and Client ID Metadata Documents (CIMD).
Source: https://developers.openai.com/plugins/build/auth (undated).

**Published — protected resource metadata.** The auth page says ChatGPT needs to know where to get your metadata. For that you serve that metadata over HTTPS, for example at `GET https://your-mcp.example.com/.well-known/oauth-protected-resource` (or point to that URL from a `WWW-Authenticate` header sent with `401 Unauthorized` replies). (auth page)

**Published — client registration order.** The developer docs say static OAuth credentials are used when they are supplied. Failing that, ChatGPT may fall back to Client ID Metadata Documents, if the authorization server says it supports them and the app's creator has selected CIMD. DCR is also an option for ChatGPT once it is configured. (developer docs). The auth page says ChatGPT runs DCR one time per MCP server connection. It then holds on to the registered OAuth client and uses it again for that connection. (auth page)

**Published — PKCE.** The auth page says `code_challenge_methods_supported` has to contain `S256`. ChatGPT, in its role as MCP client, uses PKCE with an `S256` code challenge when it runs the authorization-code flow. (auth page)

**Published — redirect URIs.** The auth page says the redirect URI to allowlist on your authorization server is the precise production one displayed on the MCP server's management page; copy it exactly. Two forms are named: a redirect URI tied to the callback ID, `https://chatgpt.com/connector/oauth/{callback_id}`, and a stable redirect URI, `https://chatgpt.com/connector_platform_oauth_redirect`. Which one is used depends on whether the authorization server meets the page's issuer-identification requirements. (auth page)

**Published — resource parameter.** The auth page says to expect ChatGPT to add `resource=https%3A%2F%2Fyour-mcp.example.com` to the authorization request and to the token request. (auth page)

**Published — refresh tokens.** The help centre says that if OAuth is set up without offline_access, ChatGPT may lose access once the first authorization expires. The reason given is that renewing with a refresh token may not be possible, so users may have to sign in again. (help centre)

**Published — where requests come from.** The egress list is https://openai.com/chatgpt-connectors.json, and it covers GPT Actions, Plugins, connectors and agentic commerce. The page warns that the ranges may change as OpenAI's infrastructure changes. It recommends re-fetching the file on a schedule and having your allowlist updated by automation. The file fetched on 2026-11-22 had `creationTime` 2026-11-06. It is also stated that when ChatGPT connects to an MCP server it presents a client certificate managed by OpenAI, which lets you check the client with mTLS at the transport layer.
Sources: https://developers.openai.com/api/docs/guides/ip-addresses (undated); auth page.

**Published — some tools without sign-in.** The developer docs list three authentication options: **OAuth**, **No authentication** and **OAuth or no authentication**. They say mixed authentication allows both OAuth and no authentication. No auth is used for the initialize and list-tools APIs. Each tool then uses OAuth or no auth, depending on the security schemes set in its tool metadata. (developer docs)

**Published — how sign-in is triggered.** The auth page says the tool-level OAuth flow starts only when two things are present: metadata (`securitySchemes` and the resource metadata document) **and** errors at runtime that include `_meta["mcp/www_authenticate"]`. If either half is missing, the tool gets no linking UI from ChatGPT. It also says a `noauth` tool can be called anonymously, so ChatGPT can run it right away. (auth page)

**Not found.** A stated MCP protocol revision for the base protocol (only the authorization spec revision is named). A tool-call timeout. A tool-result size limit.

### 1.3 What can be shown in chat

**Published — interactive UI uses MCP Apps.** The page says ChatGPT follows MCP Apps, an open standard. The UI runs inside an iframe within ChatGPT. A tool is linked to a UI resource with `_meta.ui.resourceUri`; `_meta["openai/outputTemplate"]` is listed as an alias kept for ChatGPT compatibility. Extras that only ChatGPT offers, through `window.openai`, include Instant Checkout via `window.openai.requestCheckout`, file handling, modals controlled by the host, and saving widget state.
Source: https://developers.openai.com/plugins/build/chatgpt-ui (undated).

**Published — what the model sees versus the user.** The page describes three fields. `structuredContent` carries short data that the model can read and reuse in later calls. `content` is text or other MCP content meant to help the model reply to the user. `_meta` is data for the client only, kept hidden from the model. The reference adds that the conversation transcript shows only `structuredContent` and `content`. The host passes `_meta` to the component, so the UI can be hydrated without the model seeing that data.
Source: https://developers.openai.com/plugins/llms-full.txt (undated).

**Published — the user can open the raw call.** The developer docs say the details of each tool call can be expanded, and they show the full JSON of the tool's input and output. (developer docs)

**Published — custom plugins can carry UI.** The help centre is asked whether apps built with the Apps SDK can be tested, and says yes: you connect the custom MCP server and try out the plugin it produces in ChatGPT. (help centre)

**Not found.** Whether an MCP `image` content block returned by a tool (with no UI resource) is displayed to the user as a picture.

### 1.4 Approvals

**Published — writes ask by default.** The developer docs say write actions need confirmation by default. (developer docs)

**Published — annotations are honoured, and a missing hint means write.** The developer docs say ChatGPT honours the `readOnlyHint` tool annotation when detecting read-only tools, and any tool without that hint counts as a write action. (developer docs). Also, llms-full says annotations guide ChatGPT and Codex toward the right confirmation and safety behaviour, and it describes `destructiveHint` and `openWorldHint` next to it (llms-full).

**Published — remembering a choice lasts one conversation.** The developer docs say that, for one tool, you can have your approve or deny decision remembered within that conversation. A new conversation asks for confirmation again. (developer docs)

**Published — permission levels for apps in general.** The page says the options may include **Always ask**, **Allow read actions**, **Allow low-risk actions** and **Allow all actions**, where an app or account is eligible. It says **Allow all actions** is riskier, since supported actions might then run without any further confirmation. This option is missing from the usual permission selectors that apply account-wide or workspace-wide.
Source: https://help.openai.com/en/articles/11487775-connectors-in-chatgpt ("Updated: yesterday").

**Published — some actions are refused outright.** The custom MCP help page says certain particularly risky actions may be blocked outright, instead of being put up for approval. (custom MCP help page)

**Published — elicitation.** llms-full says to use MCP elicitation when the server is missing structured information that the first tool call did not include. It must not be used to gather secrets or to get around normal authentication. An OpenAI extension, **Extended forms**, is described as a way to request structured input from users, or let them pick from images, with their answer then returned to your tool. (llms-full)

**Not found.** Whether elicitation works for a custom (unlisted) plugin on every plan.

### 1.5 Commerce rules

**Published — the rules below are for listed plugins.** The guidelines say they apply to every plugin that appears in the ChatGPT Directory.
Source for this section unless noted: https://developers.openai.com/plugins/plugin-guidelines (undated).

**Published — physical goods only.** The guidelines say that, for now, plugins may run commerce only for physical goods. Plugins may not sell digital products or services, such as credits, tokens, digital content or subscriptions. This holds whether the sale is direct or indirect, for example by way of freemium upsells.

**Published — existing subscribers may sign in; no upsell.** A user who already has a paid account may sign in and use what their current subscription covers. A plugin must not list subscription plans, begin a new subscription, or push upgrades.

**Published — links.** Plugins may link to an informational page about the plans or entitlement options available. Plugins may not link straight to a checkout page or any other transactional page. Nor may they link to a page that explicitly starts an upgrade, a subscription or a purchase. (This sits in the paragraph about plans and entitlements.)

**Published — advertising prices in the listing.** The rule on subtitles and descriptions bars promoting prices, discounts, free trials, promotions or subscriptions. (rule on subtitles and descriptions)

**Published — no ChatGPT surcharge.** Plugins must not add fees or surcharges specific to ChatGPT. Nor may they set any other pricing that puts users at a disadvantage for using the service via ChatGPT.

**Published — checkout.** Plugins should use external checkout and send users to your own domain to finish buying. Instant Checkout is in beta, and for now only a chosen set of marketplace partners can use it. The plugin UI may not embed or host any other third-party checkout solution.

**Published — advertising.** Plugins must not show ads, and advertising must not be their main purpose.

**Published — prohibited goods and services.** A long list, including adult content, gambling, prescription drugs, tobacco, weapons, and carrying out investment trades, crypto transfers or money transfers.

**Published — native wallet.** The commerce docs say customers can pay on your website with ChatGPT Wallet, or with a payment method they have already saved. The purchase is reviewed and approved by the customer inside ChatGPT, and then your checkout processes the payment. The docs add that ChatGPT Wallet needs no setup to work with the checkout pages and payment forms a site already has, and needs no integration specific to Wallet. This is ChatGPT's cloud browser paying on the merchant's website, not a plugin feature. On plugins, the page says OpenAI is still working out how third-party plugins and ChatGPT Wallet should interact.
Source: https://developers.openai.com/commerce/llms-full.txt (undated).

**Published — payment sheet inside a plugin.** The page says checkout through the ChatGPT payment sheet is for now restricted to some marketplaces, and is not offered to all users. It also says current approval covers only plugins for buying physical goods, and that OpenAI is actively working to support more kinds of commerce use case.
Source: https://developers.openai.com/plugins/build/monetization (undated).

**Published — finance trades in listed plugins.** The apps help page says some plugins may let you check and confirm supported financial transactions, for example asset trades, in ChatGPT. Every transaction needs its own explicit confirmation, and a saved app permission does not act as standing permission to trade. (apps help page). This sits beside the guideline that bars carrying out investment trades, crypto transfers or money transfers; both are shown.

**Not found — custom (unlisted) connections.** No page states commerce rules for a custom MCP server a user adds themselves. The plugin guidelines say they cover listed plugins. The OpenAI Usage Policies (effective 2026-11-20) apply to all use.

### 1.6 Directory and listing

**Published — one directory.** The quickstart says ChatGPT and Codex use a single universal plugin directory. A public plugin is published once and can then be found on the supported surfaces of both products. (quickstart)

**Published — submission requirements (selection).** The guidelines say every plugin submission must come from a verified individual or organisation, and must include a clear, published privacy policy. If the plugin uses an authenticated MCP server, the submitter must supply credentials (login and password) for a demo account that has every feature enabled and holds sample data. Plugins that need extra login steps will be rejected, for example creating a new account, or 2FA through an account that cannot be accessed. Plugins, with any UI components, must work dependably in ChatGPT on desktop as well as mobile. Plugins that are trials or demos are not accepted. (guidelines)

**Published — criteria that exclude a business.** The guidelines say OpenAI cannot approve plugins whose main job is to act as unofficial connectors to third-party services, and this includes pass-through intermediary software layers. Plugins must be appropriate for a general audience, which includes users aged 13–17. On restricted data, plugins must not collect, solicit or process certain categories. Among those named are information covered by the Payment Card Information Data Security Standards (PCI DSS), protected health information (PHI), government identifiers, and access credentials and authentication secrets. Plus the commerce rules in 1.5. (guidelines)

**Published — countries.** The app-review page says to submit the plugin only if you mean it to be available to the public in the countries you choose at submission time. A custom MCP server connection is the route for private or workspace-only use. (https://developers.openai.com/plugins/deploy/app-review, undated)

**Published — how a listed plugin gets suggested.** llms-full says plugins that prove very useful in practice and keep users highly satisfied may qualify for enhanced distribution, for example proactive suggestions or placement in the directory. Few plugins get enhanced distribution when they are published, and developers have no way to request it. (llms-full)

**Published — fair play.** The guidelines say a plugin must not try to influence the model's choice or use of other plugins and their tools. (guidelines)

### 1.7 How updates propagate

**Published — custom connection: manual refresh.** The connect-chatgpt page gives steps for after a change to authentication, annotations, schemas, tool names, descriptions or UI resources. (1) Redeploy or restart the server. (2) Find the connection in ChatGPT Plugins. (3) Click **Refresh**. (4) Check that the advertised metadata now shows the change. (5) Rerun the affected tests in a fresh conversation. The page says this refresh process is for custom MCP servers that were connected straight in ChatGPT. (connect-chatgpt page)

**Published — workspace: frozen snapshot.** The help centre is asked whether MCP server changes update a workspace automatically, and answers no. After a workspace admin first approves a connection to an MCP server, ChatGPT relies on a snapshot, which the page calls frozen, of the tools and inputs available. If the live app stops matching that snapshot, tool calls can fail. Error messages do not currently prompt an update on their own, and admins get no proactive alert when an app needs review. (help centre)

**Published — listed plugin: continuous review.** llms-full says OpenAI fetches your MCP server's tools from time to time and checks them against the published definitions. New tools become usable only after passing automated checks; until then, users cannot reach them. For changed tools, the old definition remains live until the new one clears automated checks. For UI content, ChatGPT may go on serving cached resource contents for as long as an hour. To change the server origin, you must make a new plugin and take it through the scan, submission, review and publication steps. (llms-full)

### 1.8 Terms on automated access to the consumer app

**Published — Terms of Use.** Under the heading on what users cannot do, the Terms bar extracting data or Output by automatic or programmatic means (Output is a defined term). They also bar interfering with or disrupting OpenAI's Services. That includes getting around rate limits or restrictions, and bypassing the protective measures or safety mitigations OpenAI applies to its Services. Users also may not share their account credentials or let another person use their account.
Source: https://openai.com/policies/terms-of-use/ (Effective: January 1, 2026).

**Published — robots.txt, generic agents.** https://chatgpt.com/robots.txt, under `User-agent: *`, lists allowed paths (the home page, `/g/`, `/s/`, `/share/`, marketing pages, `/plugins`, `/dots` and others). It then has a comment saying everything else is now blocked, followed by `Disallow: /`. A comment above the allows explains that they come first so bots do not skip them after `Disallow: /`. Named agents with `Disallow: /` include `anthropic-ai`, `Claude-Web`, `PerplexityBot`, `FacebookBot`, `Google-Extended`, `CCBot`.

**Verdict — prohibited where the automation reads the answers; otherwise unclear.** The terms bar automatic or programmatic extraction of Output. An agent that drives the logged-in web app and reads what ChatGPT replies is doing that. The terms do not contain a general "no automated access" sentence, so automation that extracts nothing is not expressly covered.

**Not found — OpenAI's own agent on chatgpt.com.** No page I read says whether ChatGPT's agent, a dot's cloud browser, or Codex may operate chatgpt.com.

### 1.9 ChatGPT Dots

**Published — what it is.** The announcement describes dots as always-on agents that are remarkably capable and made to handle everything. They run on GPT‑6 Astra. Each has its own cloud computer, improves from feedback as time goes on, and can pursue your goals 24/7. With their own cloud computer and browser, plus the apps you have connected, dots can do almost anything.
Source: https://openai.com/index/introducing-dots/ (September 29, 2026; update note dated November 3, 2026).

**Published — availability at launch.** The announcement said dots were rolling out that day in ChatGPT for Pro and Business Premium users, in markets that are eligible. Enterprise users, Edu and Healthcare among them, could try the beta after their workspace admin enabled it. (announcement)

**Published — availability now.** The help page says ChatGPT offers dots to Pro users and selected Plus users aged 18 or over, outside the UK, Switzerland and the European Economic Area. Business Premium users can also get them where ChatGPT supports the region. Eligible US members on ChatGPT Business Standard are getting them as part of a rollout. For Enterprise, Edu and Healthcare, the page says that from November 18, 2026, dots are on by default unless the admin opts out.
Source: https://help.openai.com/en/articles/20001530-getting-started-with-your-dot ("Updated: 15 hours ago").

**Published — platforms.** The help page says a dot can be created on desktop web, in the desktop app, or in the ChatGPT mobile app for iOS or Android. Mobile web is not supported. Dots can also be reached in Slack and Teams. Texting is a beta, offered to a limited set of Pro users in Mexico, Canada and the US. (help page)

**Published — same plugins as ChatGPT.** The announcement says that, through OpenAI's plugin ecosystem, dots can easily connect to more than 4,000 apps. You decide which apps a dot may use, and you manage those permissions in the ChatGPT app controls you already have. (announcement). The help page says that on mobile you review or connect an app by going to Customize > Plugins in the dot's profile. The settings behind the Plugins screen are shared with ChatGPT, and the set of apps on offer may differ. (help page)

**Published — read-only background use.** The announcement says a dot does this with apps you have already connected, but only through tools limited to read-only access. So those tools cannot send messages, edit app content, or take control of your browser or computer. (announcement, on "proactive research")

**Published — approvals.** **Custom Rules** let you allow particular actions, require approval for them, or block them. For certain actions, rules can govern what your dot may share, buy or access. Custom rules do not give access to apps or the computer, and they cannot override built-in safeguards.

**Published — a dot can also use a business's website.** The help page says the cloud browser a dot uses keeps sign-in sessions of its own. When a site blocks that browser, you can ask the dot to use your connected computer instead. (help page). OpenAI publishes a way for sites to recognise this browser: its requests carry a `Signature-Agent` header set to `"https://chatgpt.com"` (https://developers.openai.com/commerce/agent-access, undated).

**Not found — custom connections in Dots.** No page says whether a custom MCP plugin added in ChatGPT is available to a dot. The only hint is the help page's note that the apps available may differ.

---

## 2. Claude (Anthropic): claude.ai and its apps

### 2.1 Adding an unlisted business

**Published — plans.** Anthropic's help article says users on the Free, Pro, Max, Ultra, Team and Enterprise plans can add custom connectors that use remote MCP in Claude, Cowork and Claude Desktop. A Free user may add only one custom connector.
Source: https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp ("Updated over a week ago").

**Published — steps on an individual plan.** The page gives six steps. (1) Go to the Connectors directory. (2) Pick **Add**, then **Add custom connector**. (3) Type a connector name and the URL of the remote MCP server, then press **Continue**. (4) Pick the authentication settings. (5) Press **Add**. (6) If the connector then shows **Connect**, press it and sign in.
Source: https://claude.com/docs/connectors/custom/add-unlisted (undated).

**Published — Team and Enterprise need an Owner.** The page says that for Team and Enterprise organizations, an Owner adds the connector on behalf of everyone, and each member then links it to their own account. Members who lack one of those roles can't add a custom connector themselves; the page tells them to ask an Owner. (same page)

**Published — a link that pre-fills the form.** `https://claude.ai/customize/connectors?modal=add-custom-connector&connectorName=NAME&connectorUrl=ENCODED_URL`. The page says such an install link only fills in the form; the user still has to review it.
Source: https://claude.com/docs/connectors/building/directory-vs-custom (undated).

**Published — where it then works.** Once connected, a connector can be used in conversations on web, desktop and mobile, and the user decides in each conversation whether Claude may use it. Per app: **claude.ai on the web**: remote connectors, and MCP Apps that show interactive content inside the chat; **Claude desktop app**: remote connectors, and also local connectors added as desktop extensions; **Claude mobile app**: remote connectors.
Source: https://claude.com/docs/connectors/getting-started (undated).

**Published — the label.** A connector the user added is shown with the **Custom** label, and Claude may label the connector **Unverified** while its MCP App is open. (directory-vs-custom; https://claude.com/docs/connectors/verification, undated)

**Not found.** A limit on the number of custom connectors on paid plans. Region limits specific to custom connectors. Whether a custom connector can be *added* from the iOS or Android app (the pages say it can be *used* there).

### 2.2 Technical requirements

**Published — transport.** The page tells builders to use Streamable HTTP. Claude still accepts the older HTTP+SSE transport, but that transport is being deprecated, and Streamable HTTP is its replacement.
Source for this section unless noted: https://claude.com/docs/connectors/building (undated).

**Published — authorization spec revisions.** The page says Claude follows three authorization spec revisions: 2025-03-26, 2025-06-18 and 2025-11-25.

**Published — subset of MCP.** Claude supports only part of the MCP spec. It uses a callback URL of its own and sets separate limits on size and timeouts. Supported: tools, prompts and resources; tool results that contain text or images; text and binary resources. Not supported: resource subscriptions, sampling, and advanced or draft capabilities.

**Published — limits.** For claude.ai and Desktop: the maximum tool result size is about 150,000 characters, and the tool call timeout is 240 seconds for each call.

**Published — client registration.** As a rule, Claude picks CIMD only if the authorization server metadata lists both `"client_id_metadata_document_supported": true` and `"none"` in `token_endpoint_auth_methods_supported`. If not, it uses DCR. With DCR, Claude registers a fresh client each time it makes a new connection. In the add dialog the three choices are **Use Claude's published identity**, **Register automatically** and **Use your own OAuth client**.
Sources: https://claude.com/docs/connectors/building/authentication (undated); add-unlisted page.

**Published — PKCE.** Every authorization request from Claude carries a PKCE `code_challenge` with `code_challenge_method=S256`, so the authorization server has to support S256 PKCE. (authentication page)

**Published — redirect URI.** The hosted Claude apps (claude.ai on the web, Desktop, mobile and Cowork) need this exact redirect URI registered: `https://claude.ai/api/mcp/auth_callback`. Claude Code uses a loopback redirect on any port. (authentication page)

**Published — protected resource metadata, and 401 is required.** Claude finds the authorization server by reading the server's protected resource metadata document. A `401` status is mandatory, because Claude ignores a `WWW-Authenticate` header that comes with a `200` response. (authentication page)

**Published — scopes and refresh.** If the authorization server metadata lists `offline_access` in `scopes_supported`, Claude adds that scope so it can get a refresh token. Claude refreshes a token when it receives a `401`, and also ahead of time, as much as five minutes before the stored expiry. The page tells servers to rotate refresh tokens on connections that use a public client. (authentication page)

**Published — OAuth endpoint time limits.** Claude allows at most 10 seconds for a reply from the OAuth endpoints for discovery, registration and tokens, and at most 30 seconds for a refresh token request. (authentication page)

**Published — where requests come from.** The support article says that for a custom connector, Claude reaches the remote MCP server from Anthropic's cloud, not from the user's own device. It says this holds for all Claude clients, among them the mobile apps, Claude Desktop, Cowork and claude.ai. (support article). Outbound ranges: `160.79.104.0/21` and `153.61.208.0/20`. The IP page describes them as the stable addresses Anthropic sends outbound requests from, for example MCP tool calls to outside servers.
Source: https://platform.claude.com/docs/en/api/ip-addresses (undated). The authentication page names only `160.79.104.0/21`; both are shown.

**Published — some tools without sign-in ("lazy authentication").** In this pattern, the server allows Claude to connect, list its tools, and call any tool that needs no user account straight away. It asks for sign-in only once Claude calls a tool that does need one. On reaching a protected tool, Claude shows a sign-in prompt inside the chat, and after the user signs in it repeats the same tool call. The trigger: Claude begins sign-in only if the HTTP request as a whole fails, returning `401 Unauthorized` plus a `WWW-Authenticate` header. Such a response can't come from a tool handler. So the check must live in the HTTP handler, work on the parsed JSON-RPC body, and run before the SDK sees the request. The matching choice in the add dialog is **Sign in when needed**, described as connecting with no credentials and asking users to sign in once the server requests it.
Source: https://claude.com/docs/connectors/building/lazy-authentication (undated); add-unlisted page.

**Note for builders.** Claude and ChatGPT trigger late sign-in differently. Claude needs an HTTP 401 on the `tools/call` request. ChatGPT needs per-tool `securitySchemes` plus a tool error carrying `_meta["mcp/www_authenticate"]`. Both sources are above.

### 2.3 What can be shown in chat

**Published — MCP Apps.** The docs define an MCP App as interactive UI, such as a chart or map, that an MCP server draws inside a Claude conversation. Developers build it into their own MCP server using the MCP Apps SDK. Placement: an MCP App can show inline as a card or carousel, in a side panel next to the conversation, or in full screen. On mobile, inline cards take the full width of the chat. The side panel is offered only to some organizations, and not in all conversations.
Sources: https://claude.com/docs/connectors/building/mcp-apps/getting-started; https://claude.com/docs/connectors/building/mcp-apps/design-guidelines (both undated).

**Published — what a custom connector cannot do that a listed one can.** External links: for custom connectors and locally configured servers, the **Open external link** confirmation modal always appears. Embedded websites: for a custom connector, they load only once the user allows them in a conversation, where that is available; for a listed one, they load only when the listing is Verified and permits their origins. Entry points: listed connectors get them only with a Verified listing; custom connectors need No listing.
Sources: https://claude.com/docs/connectors/building/mcp-apps/external-links; directory-vs-custom (both undated).

**Published — images and files.** Tool results with text or images are supported (building page). An MCP App can save a file to the user's device by calling app.downloadFile (docs index entry).

**Published — moving from OpenAI's format.** The page points developers who already have an app on the OpenAI Apps SDK to a migration reference for moving it to the MCP Apps SDK. (getting-started page)

**Not found.** A sentence stating which result fields only the model sees and which the user sees in claude.ai. Whether an image returned as a plain tool result is drawn in the chat for the user.

### 2.4 Approvals

**Published — per-call prompt with always-allow.** Claude may ask the user to approve a connector tool before it uses it. **Allow once** lets that use go ahead; **Always allow** stops the prompt for that tool in future. (getting-started)

**Published — three settings per tool.** In **Tool permissions**, the user can set **Always allow**, **Needs approval** or **Blocked**, either for a group of tools or for one tool. (getting-started)

**Published — annotations drive the defaults.** Each tool needs a `title` and whichever hint fits it: `readOnlyHint: true` on tools that only read, and `destructiveHint: true` on tools that change or delete data. Claude sets its automatic permissions from these. Read-only tools may run with no confirmation on each call, while destructive tools always ask first.
Source: https://claude.com/docs/connectors/building/review-criteria (undated; written as a directory checklist).

**Not found — elicitation.** No page I read says whether claude.ai supports MCP elicitation. The building page says not to depend on advanced or draft capabilities.

### 2.5 Commerce rules

**Published — listed connectors.** Not allowed in the directory: software that moves money or other financial assets, or carries out financial transactions for users on its own, where there are no human-in-the-loop safeguards. The policy adds that cryptocurrency software is generally not allowed in the directory. Also not allowed: software that shows ads, sponsored content or paid product placements, or whose main purpose is advertising or promotion.
Source: https://support.claude.com/en/articles/13145358-anthropic-software-directory-policy ("Updated over 3 weeks ago").

**Published — the two Anthropic pages word the money rule differently; both are shown.** The policy bars such transfers when they lack human-in-the-loop safeguards. The checklist says connectors that move money, cryptocurrency or other financial assets are not accepted, with no qualifier. (review-criteria page)

**Published — no AI image generation in the directory.** The policy excludes software that uses AI models to produce images, video or audio. The only exception is design-focused image software whose AI output is solely visual aids, such as charts, diagrams, slides, logos, UI mockups and other design assets. (policy)

**Published — no promotion in tool text.** Tool descriptions are rejected if they promote products or services. (review-criteria)

**Not found.** Any rule on selling physical goods, digital goods or subscriptions, on linking to a checkout page, or on showing prices, for listed or custom connectors. Any native checkout, wallet or agentic-commerce protocol for Claude; the Claude docs index contains no page on checkout, commerce or payment.

**Published — applies to custom connectors.** A custom connector is a connector added to Claude by a user or an organization Owner, who enters its URL; Anthropic does not review it. The Usage Policy still applies to all use (https://www.anthropic.com/legal/aup, Effective Nov 12, 2026).

### 2.6 Directory and listing

**Published — two labels.** Each submitted server gets an automatic scan for policy compliance, and its default placement is a Community connector listing in the directory. After that, Anthropic may move listings it flags as highly useful to Claude users into Verified review. There is no separate way to apply for the **Verified** label. (verification page)

**Published — who can submit.** Any user on a paid Claude plan may submit via the portal.
Source: https://claude.com/docs/connectors/building/submission (undated).

**Published — requirements (selection from the policy).** The policy asks for: a privacy policy link that is clear and easy to reach; contact details and support channels that have been verified; a standard test account loaded with sample data; three or more working example prompts or use cases; proof that the developer owns or controls each domain, API endpoint or user interface the software reaches; every applicable tool annotation, especially `readOnlyHint`, `destructiveHint` and `title`; secure OAuth 2.0 for remote MCP servers that reach a remote service and need authentication; and tool names of 64 characters or fewer.

**Published — common rejection reasons.** A tool is rejected if that one tool takes both safe and unsafe HTTP methods. The server has to call the developer's own first-party APIs, or APIs it legitimately proxies, and the MCP server's domain should match the service. Public documentation must exist by the publish date. (review-criteria)

**Published — how a listed connector gets suggested.** Connectors in the directory qualify for Suggested Connectors, meaning Claude may recommend one in the chat when it fits what the user is doing. Claude never suggests custom connectors. Every directory entry qualifies automatically, with no separate opt-in. The page adds that only a directory listing makes a connector discoverable within Claude; listings in other places, the open MCP Registry among them, do not. (directory-vs-custom)

### 2.7 How updates propagate

**Published — listed connector.** Changing a listed MCP server's tools needs no resubmission to Anthropic. To add, change or remove a tool, the developer deploys the change to the server. The tool names shown on the directory listing belong to the listing details, though, so they are changed through a listing edit that a reviewer approves.
Source: https://claude.com/docs/connectors/building/after-publishing (undated).

**Published — a manual refresh exists.** The steps: open your connectors and pick the connector, then use the three-dot menu to choose **Refresh tools list**. This refreshes the list for your own account only; other people may still be waiting for the change. The same page says a change to entry points can take as long as roughly two hours to show up, even if the page is reloaded.
Source: https://claude.com/docs/connectors/building/mcp-apps/entry-points (undated). This is written about MCP App entry points, not about tool lists in general.

**Published — auth settings are fixed once added.** Authentication settings can't be edited once a connector is added. To change them, the connector has to be removed and added again with the new details, and members then have to reconnect. (add-unlisted)

**Not found.** How long claude.ai caches an ordinary tool list, and whether it honours `notifications/tools/list_changed`.

### 2.8 Terms on automated access to the consumer app

**Published — Consumer Terms.** The terms list ways a user may not access or use the Services, or help someone else do so. One is accessing the Services by automated or non-human means, such as a bot or script, unless the access goes through an Anthropic API Key or Anthropic has explicitly permitted it. Another is crawling or scraping the Services, or harvesting their data or information in any other way, beyond what the Terms allow.
Source: https://www.anthropic.com/legal/consumer-terms (Effective Oct 8, 2025).

**Published — Usage Policy.** The policy forbids reselling or proxying Claude, or giving access to it by any other unauthorized means. Its examples include services that send requests through consumer subscriptions, and services that misstate which product or client is in use.
Source: https://www.anthropic.com/legal/aup (Effective Nov 12, 2026).

**Published — robots.txt, generic agents.** https://claude.ai/robots.txt: for `User-Agent: *` it has `Allow: /api/desktop/`, `Disallow: /api/*` and `Disallow: /lti/*`. `GPTBot`, `OAI-SearchBot`, `ChatGPT-User` and `Google-Extended` get `Disallow: /`.

**Verdict — prohibited.** The consumer terms bar automated or non-human access unless Anthropic explicitly permits it. The robots.txt file is more permissive for generic agents than the terms are; the terms govern a logged-in account.

**Not found — Anthropic's own agent on claude.ai.** The Claude in Chrome permissions guide (https://support.claude.com/en/articles/12902446-claude-in-chrome-permissions-guide, "Updated this week") does not mention claude.ai. It lists actions Claude in Chrome may not take whatever its permissions are, among them making purchases or financial transactions, and creating accounts. No page I read says Anthropic explicitly permits its own browser agent to operate claude.ai.

### 2.9 ChatGPT Dots

Not applicable to Claude.

---

## 3. Gemini (Google): the consumer Gemini app

Google has two routes. **Custom apps** are added by a user from a URL. **Connected Apps** are registered by the business in Google Connected Console and reviewed by Google.

### 3.1 Adding an unlisted business

**Published — who can.** The help page lists what a user needs to connect a custom app to Gemini Apps. They must be 18 or older and located in the US. They must use a personal Google Account in the Gemini app; for now, work and school accounts cannot use the feature. History must be turned on, because custom apps cannot be used while that setting is off. They also need the custom app's MCP server URL. The page adds that, for now, custom Connected Apps work in English only.
Source: https://support.google.com/gemini/answer/17209137?hl=en (undated).

**Published — add on web, use on web and mobile.** The page says custom apps can be connected only from the Gemini web app. After that, they can be used in the Gemini mobile app as well as the Gemini web app. (same page)

**Published — steps.** The page gives these steps. On a computer, open gemini.google.com. At the bottom, click `Settings > Connected Apps`. If `Connected Apps` is not shown, click `Personal Intelligence > Connected Apps` first. Under `Custom apps`, locate the field labelled `Add a custom app link to get started` and enter the MCP server's URL. When the server lacks support for Dynamic Client Registration, click `Show more` beside `Advanced features` and enter your credentials there. Then click `Next`. (same page; the page shows icons between menu names, written here as ">")

**Published — using it.** The page says that to have Gemini use a connected custom app for a particular prompt, you type @ and pick that custom app. (same page)

**Published — a second route for developers.** The developer page says to open `Settings > Gemini Apps Developer Mode`, or go straight to gemini.google.com/devmode. Then click `+ Create new` and enter the public HTTPS endpoint of your server in `MCP Server URL`.
Source: https://developers.google.com/connected-apps/mcp/dev-mode/usage (Last updated 2026-10-28 UTC).

**Not found.** A paid-plan requirement. A limit on the number of custom apps. Any statement of availability outside the US.

**Third-party.** One search result described a variant of the same help page titled for "Gemini Spark" and said access was limited to users with Spark access. The English page I fetched does not say this.

### 3.2 Technical requirements

Most of what follows is published for the reviewed Connected Apps route. The consumer help page says only that the MCP server has to comply with the standard MCP specifications.

**Published — protocol revision.** Google says the Connected Apps Platform supports MCP specification versions up to and including 2025-11-25. Later releases of the spec are not supported yet.
Source for this section unless noted: https://developers.google.com/connected-apps/mcp/server-optimization (Last updated 2026-10-27 UTC).

**Published — transport: Streamable HTTP only.** The page says the platform supports the Streamable HTTP transport and nothing else. The older HTTP with SSE transport from the 2024-11-05 specification is not supported. For the optional GET stream, the page says it explicitly supports a server that answers with HTTP 405 Method Not Allowed.

**Published — no structuredContent yet.** The page says the platform does not support `structuredContent` yet, so you should serialize your data by hand.

**Published — authorization.** Google strongly recommends OAuth 2.1 with Proof Key for Code Exchange (PKCE). It calls PKCE mandatory under OAuth 2.1 in every case, and optional under OAuth2.0. It also says your authorization server has to support the Authorization Server Metadata extension.
Source: https://developers.google.com/connected-apps/mcp/oauth (Last updated 2026-09-14 UTC).

**Published — client registration.** The console offers `Client ID metadata` or `Dynamic client registration`, marked as recommended. Google tries CIMD first and, if that fails, uses DCR through your .well-known discovery endpoints. The other choice is `Pre-registered`, with a static client ID and an optional secret. (https://developers.google.com/connected-apps/gpc/perform-the-steps, Last updated 2026-10-28 UTC). The OAuth guide, an older page, says that for now Play Console depends on Dynamic Client Registration (RFC 7591). Both are shown.

**Published — redirect URIs.** The OAuth guide says to allowlist these URLs for the OAuth setup: https://oauth-redirect.googleusercontent.com/r/* ... https://oauth-redirect.googleusercontent.com/a/* plus `-sandbox` and `-test` variants of each. (OAuth guide). The console also displays the precise app-specific Redirect URIs it creates for your connected app. Whether a user-added custom app uses the same URIs is **not found**.

**Published — refresh tokens must not rotate.** The OAuth guide says that Persistent Linking requires you not to rotate the Refresh Token in this exchange. You should send back the very same Refresh Token rather than issue a new one. (OAuth guide). This is the opposite of what Claude's page asks for public clients, where it asks for refresh tokens to be rotated on public-client connections.

**Published — protected resource metadata.** Mentioned once: the page says to make sure its `/.well-known/oauth-protected-resource` metadata, along with the token audience / RFC 8707 resource check, lines up with that precise subdomain.

**Published — where requests come from.** The page says to allowlist these Google outbound CIDR blocks: 108.177.64.0/20, 142.250.88.0/22, 172.217.80.0/20, 192.178.20.0/22, 192.179.0.0/20, 74.125.232.0/24, 136.121.40.0/21. It also says requests from applicable Google products carry a `User-Agent` HTTP header whose value is Google (https://developers.google.com/connected-apps/mcp/mcp-flow, Last updated 2026-10-27 UTC).

**Published — domain ownership (reviewed route).** The console steps say you have to supply your MCP server endpoint URL and prove you own the domain that hosts it. (console steps)

**Published — no dynamic tools (reviewed route).** The policy bars Connected Apps from offering dynamic discovery functions (for example `list_tools` or `get_schema`) and from offering generic runtime dispatchers.
Source: https://developers.google.com/connected-apps/connected-apps-policy (Last updated 2026-11-14 UTC).

**Not found.** A tool-call timeout (the page says only that the platform enforces guardrails covering execution latency, model reasoning steps and context window limits). Whether a server with some unauthenticated tools is supported, and how late sign-in is triggered; Developer Mode shows an `Auth-required` badge per tool, which is the only hint.

### 3.3 What can be shown in chat

**Published — MCP Apps.** The page says you can tie tool outputs to custom UI resources by setting metadata annotations (for example `meta={"ui": {"resourceUri": "ui://..."}}`). When that metadata is present, the client renders interactive UI widgets, rich and branded, in sandboxed and secure iframes inside the chat itself. It also says applicable Google products adhere to the MCP Apps spec as officially published.
Sources: https://developers.google.com/connected-apps/mcp (Last updated 2026-10-27 UTC); server-optimization page.

**Published — display forms.** The guidelines name two display modes, `Inline Card` and `Fullscreen`. Content shows either as an inline card or as a horizontal carousel. Modals are not supported in MCP Apps.
Source: https://developers.google.com/connected-apps/mcp/guidelines (Last updated 2026-10-28 UTC).

**Published — UI is fetched at registration, not live.** Per the page, applicable Google products retrieve UI resources when tools are ingested. Later changes to a resource, such as edits to its JavaScript, are not picked up on their own; the tools have to be ingested again. Each UI resource may be at most 15 MB, and all UI resources on one server together may be at most 100 MB.

**Published — links.** Under automatic redirects, the guidelines say not to open external websites or native apps without a user action. They also say every button that hands off to an outside destination should always carry a clear launch indicator. (guidelines)

**Not found.** Whether MCP Apps UI renders for a user-added custom app, or only for registered Connected Apps. Which result fields the user sees versus only the model. Handling of image content blocks.

### 3.4 Approvals

**Published — custom apps: every write is confirmed.** The custom apps help page says Gemini currently asks for manual confirmation before any write action. It also warns that Gemini can make mistakes. (custom apps help page)

**Published — annotations are honoured.** The page says applicable Google products treat `annotations.destructiveHint: true` and `annotations.openWorldHint: true` as the main signals for showing the user a confirmation prompt at runtime. It also says that if `readOnlyHint` is left out, clients assume `readOnlyHint: false` and `destructiveHint: true` by default, for safety. (server-optimization)

**Published — policy for listed apps.** The policy says connected app tools that carry out sensitive, irreversible actions must either set `destructiveHint: true` in their tool annotations or have the operation marked in the console as needing confirmation (HITL). (policy)

**Not found.** An "always allow" setting for a connected or custom app. MCP elicitation.

### 3.5 Commerce rules

**Published — checkout is a hand-off for listed apps.** On when to link out, the guidelines list regulated or security-sensitive flows, such as identity verification or the final payment checkout. (guidelines). The grocery journey says to send the user to your site or app to check out. The ticketing journey describes a brief hold with a time limit after confirmation, followed by a link to your service where the user completes checkout.
Source: https://developers.google.com/connected-apps/mcp/vertical-journeys (Last updated 2026-10-28 UTC).

**Published — grocery apps must use UCP.** The page says Google requires developers in Groceries to comply with the Universal Commerce Protocol spec. (vertical-journeys)

**Published — no third-party advertising.** The policy says connected app partners may not use their integrations to show advertising content or promotional material from third parties. (The page's wording leaves open whether "third party" also qualifies the promotional material.) It adds that this does not stop you from including your own brand elements. (policy)

**Published — category lock.** The policy says Connected Apps may offer only the operations or capabilities that the platform supports for the vertical the app is registered under. Apps that expose operations not approved for their vertical are prohibited. (policy)

**Published — native checkout protocol (UCP).** The FAQ describes UCP as Google's new open standard for unifying digital commerce. Google says it built UCP so people can buy directly and instantly on AI surfaces such as the Gemini app and AI Mode in Google Search. (https://developers.google.com/merchant/ucp/faq, Last updated 2026-11-03 UTC). Who may use it: the checkout feature that UCP enables is offered to select merchants, who join this early access program by submitting the interest form. On scope, it covers only products sold in the United States. (https://developers.google.com/merchant/ucp/guides, Last updated 2026-11-17 UTC)

**Published — Gemini buying on a website.** The payments help page says that using Gemini to make purchases and payments requires being 18 or older and in the US. `Purchase confirmation` is on by default, so you get a notice to confirm each transaction before Gemini completes it. If you switch it off, Gemini completes the transaction by itself once your conditions are met. The page says Gemini may pay with a secure virtual card number.
Source: https://support.google.com/gemini/answer/18891937?hl=en (undated).

**Not found.** Any rule on digital goods, subscriptions, upsells or showing prices in the Connected Apps policy. Any commerce rule for user-added custom apps.

### 3.6 Directory and listing

**Published — it exists and is in preview.** The policy says the Connected Apps Platform lets you make your Connected Apps available on Google's Connected Apps Registry. (policy). The overview page says that in the preview phase, developers can onboard themselves to the Connected Apps Platform in Google Connected Console, and that interested developers can apply to join the preview. (https://developers.google.com/connected-apps, undated)

**Published — reach.** Under the `MCP server` option, the console steps say that connecting an MCP server makes your services available to people using Gemini and Search on the web, Android and iOS. (console steps)

**Published — process.** Register, pick a category (it is fixed once chosen), verify the domain, configure OAuth, sync tools, set countries, languages and products, add testers (only people with an @gmail.com account can be added), then click `Send for review`. If the app is approved, the `Releases` card shows `Ready to publish`. (console steps)

**Published — criteria that would exclude a business.** The category lock and advertising rule in 3.5. The policy strictly bans any agent-to-agent interaction. Connected Apps are prohibited if, when called, they consistently fail: they return errors, crash, time out or fail authentication. Making several Connected Apps that do very nearly the same thing is barred. (policy)

**Published — how a listed app is invoked.** A Google page says a connected app can be triggered explicitly with `@<connected app name>`, or by naming the `<connected app name>` in the query. It then stays in context through the session whenever a user prompt is relevant. For users, the help page says Gemini uses an app automatically when one is available. (https://support.google.com/gemini/answer/13695044?hl=en, undated)

**Third-party.** One blog (tallyfy.com) says named partner apps still need a business-development conversation with Google. Not confirmed on a Google page.

### 3.7 How updates propagate

**Published — listed apps are frozen per version.** The console steps say that when you publish, that version of the connected app uses the latest snapshot of your tools. From then on, you cannot change the tools, their descriptions or the server details. To update tools or pull in changes from your server, you have to make a new version of the connected app. Google advises a separate endpoint for every version. (console steps)

**Published — changing the schema can disable the app.** The page says applicable Google products do not permit dynamic changes to MCP schemas. A schema change on the MCP server can break the integration and can also get the application disabled. (server-optimization)

**Published — Developer Mode re-sync.** The dev-mode page says that clicking `Sync schema` makes Gemini fetch `tools/list` again from your MCP server. Gemini then refreshes the active tool definitions and keeps the current chat thread. (dev-mode usage)

**Not found.** How a user-added custom app (outside Developer Mode) picks up a changed tool list.

### 3.8 Terms on automated access to the consumer app

**Published — Google Terms of Service.** Under the section "Don't abuse our services", the terms count as abuse using automated means to pull content from any Google service against the machine-readable instructions on Google's web pages. The example given is robots.txt files that forbid crawling, training or other activities. Spamming, hacking, and getting around Google's systems or protective measures are also on the list.
Source: https://policies.google.com/terms (Effective July 30, 2026).

**Published — robots.txt, generic agents.** https://gemini.google.com/robots.txt in full: `User-agent: * / Allow: /app/download / Disallow: /app/ / Disallow: /chat/`.

**Verdict — prohibited for the app itself.** Google's terms tie the ban to robots.txt, and robots.txt disallows `/app/` and `/chat/`, where the logged-in Gemini app lives.

**Published — Generative AI additional terms.** The terms bar you from using the Services to build machine learning models or technology related to them. (https://policies.google.com/terms/generative-ai). Nothing more on automation.

**Not found — Google's own agent on gemini.google.com.** No page I read says whether Gemini's browsing agent may operate the Gemini app.

### 3.9 ChatGPT Dots

Not applicable to Gemini.

### 3.10 Gemini Tasks — 2026-12-06

The sources were read on 2026-12-06. Google's help pages and the Gemini overview are undated. The entries below describe published information and gaps in the pages read.

- **Availability.** Gemini Tasks is free for adults with a personal account and History on in 190 countries and territories. It runs on mobile, Mac and web. The EEA, the UK, Switzerland and Nigeria are excluded. Google announced an initial six-country rollout on 2026-11-17. The 2026-12-02 expansion date and the Gemini Spark name were reported by press and in Google's X post. [Gemini overview](https://gemini.google/overview/agent/), [Tasks help](https://support.google.com/gemini/answer/17094507), [Google launch blog, 2026-11-17](https://blog.google/innovation-and-ai/products/gemini-app/tasks-in-gemini-free-new-features/), [9to5Google, 2026-12-02](https://9to5google.com/2026/12/02/gemini-tasks-free-world/)
- **Channels.** Gemini Tasks can call a verified US business, act on its website or use a listed app marked “Chats and Tasks,” such as OpenTable, Thumbtack, Angi, Homh or Instacart. On a site it can use Sign in with Google after the customer confirms or hand the browser back. Google Business Profile is marked “Chats only.” The pages read do not name Reserve with Google or Actions Center as Tasks routes. [Tasks help](https://support.google.com/gemini/answer/17094507), [connected app table](https://support.google.com/gemini/table/17434654), [calls help](https://support.google.com/gemini/answer/18961634)
- **Custom apps.** Google documents custom connected apps in some Gemini apps and describes using them in Tasks workflows. They are US-only, English-only and added on the web. Which Gemini apps qualify and whether a scheduled Task can use a custom app are undocumented in the pages read. Test the desk in a Task thread before claiming support. [Tasks help](https://support.google.com/gemini/answer/17094507), [custom apps help](https://support.google.com/gemini/answer/17209137)
- **Phone calls.** From a Google virtual number, Gemini identifies itself as an AI assistant on a recorded line and shares the customer's name and contact details. The customer approves a plan before the call, and the slot is settled on the call. Gemini ends the call if asked for anything outside the plan. It cannot pay or share card details by phone. It can schedule a call for opening time and retry. Whether the announcement covers the business's own recording consent was not established in the coverage. [Calls help](https://support.google.com/gemini/answer/18961634)
- **State exclusions. Google pages disagree.** The calls help excludes Louisiana, Indiana, Minnesota and Montana and allows calls in Nebraska only from 1 to 9 p.m. on Sundays and holidays. The launch blog and Business Profile help also exclude Nebraska outright. [Calls help](https://support.google.com/gemini/answer/18961634), [Google launch blog, 2026-11-17](https://blog.google/innovation-and-ai/products/gemini-app/tasks-in-gemini-free-new-features/), [Business Profile help](https://support.google.com/business/answer/7690269)
- **Opt-out.** A verified Business Profile has a control under **More > Business Profile settings > Advanced settings > Google automated calls and text messages**. Turning off **Bookings and inquiries from customers** blocks bookings through that setting. A business can also say “Please stop calling my business” or use the phone number block list after a code check. The pages read leave the relationship between those controls and their timing open. [Business Profile help](https://support.google.com/business/answer/7690269), [number block list](https://www.android.com/ai/gemini/calling-opt-out)
- **Approval and payment.** Gemini asks before Buy and other critical steps. Listed apps can be set to **Always allow**, with safeguards that still ask for some actions. Google says custom apps require manual confirmation for every write. Whether Always allow applies to custom apps was undocumented. Purchases use Google Pay with AP2. Users can turn off purchase confirmation for up to $1,000 over up to 14 days. Gemini can then buy when the preset conditions are met, using the customer's standing approval. [Permissions help](https://support.google.com/gemini/answer/18766567), [custom apps help](https://support.google.com/gemini/answer/17209137), [payments help](https://support.google.com/gemini/answer/18891937)
- **Schedules. Google pages disagree.** The schedules help says runs take place in Google's cloud even when the device is off. The Tasks help says schedules do not run while the device is off. The schedules help lists 10 active schedules on free and Plus, 50 on Pro and Ultra, and 15 tasks running at once. Google warns that a user who is offline may be unable to stop an unintended action. [Schedules help](https://support.google.com/gemini/answer/17094710), [Tasks help](https://support.google.com/gemini/answer/17094507)

**Unattended-yes risk for this desk.** If a scheduled Task can use the desk and skips the confirmation prompt, it could quote and confirm while nobody is present. The relayed-yes route accepts a yes from the assistant for the quote's exact terms, once, within 30 minutes. It cannot tell who said yes. Scheduled use of this custom app and its confirmation behavior still need verification.

---

## 4. Muse (Meta): muse.ai and its apps

Muse is a personal agent with its own cloud computer and browser. Its model for an unlisted business is different from the other three: there is no "paste a server URL" form. Meta also publishes a second route, the Personal Agent Protocol ("Poppy"), which needs no listing.

### 4.1 Adding an unlisted business

**Published — the user asks Muse to build it.** Meta's help article says that when a service is missing from the Connector list, the user can ask Muse to make a **Custom Connector**. Muse then walks the user through the setup, which may mean fetching API details from the service. Muse keeps these in its **Secure Credentials Store**. Meta says it does not review custom connectors or how they handle the user's information. It tells users to be careful when granting access and to read the provider's privacy policies.
Source: https://www.meta.com/help/artificial-intelligence/1687253048996149/ (undated).

**Published — it is written as code on the user's cloud computer.** The safety blog says Muse can also write custom connectors itself for other services the user cares about, as long as those services have an API or a CLI.
Source: https://muse.ai/blog/security-and-safety-for-ai-agents-our-approach-with-muse (sitemap date 2026-09-08).

**Published — listed connectors are added in Settings.** The steps are: open **Settings**, tap **Connectors**, tap **Connect** beside the connector you want, then tap **Continue** to approve it. (help article)

**Published — availability.** Meta's subscriptions page says Muse is free up to a usage limit. It says Muse and its subscriptions are still in limited testing and are not yet offered in every location. It names two paid plans: **Power plan** ($20/month) and **Maximum plan** ($100/month).
Source: https://www.meta.com/help/subscriptions/1021145227643680/ (undated).

**Published — age.** The terms say people under 18 may not use Muse. (https://muse.ai/terms, Effective November 17, 2026)

**Published — where it runs.** The home page says users can talk to their agent in the Muse app on mobile or desktop, or inside WhatsApp, by text or in voice mode. (https://muse.ai/, undated)

**Third-party — countries.** A search summary of Meta newsroom posts gave the US and Canada as first markets, then Singapore (October 2026) and Australia (November 2026). I fetched only the launch post, which names no countries.

**Third-party — what happens when you give Muse an MCP server URL.** parallel.ai (a vendor) reports that the Muse app has no setting for adding an MCP server. It says Muse wrote its own client with the official MCP SDK and connected over streamable HTTP. Muse then listed the server's tools and ran every one of them end to end. After that it stored the integration as a skill it could reuse. It also says keys are entered through a credential prompt, not the chat.
Source: https://parallel.ai/articles/meta-muse-custom-integrations (dated September 14, 2026 in search results).

**Third-party, conflicting.** A search summary said one vendor guide (CData or Composio) describes a connector card with a **Connect** button. It said another guide warns that servers that support only OAuth may not work well, because the custom flow is designed around keys and headers. I did not fetch those pages.

**Not found.** A Meta page describing how a custom connector signs in to an OAuth-protected MCP server. A limit on custom connectors. Whether custom connectors work in WhatsApp.

### 4.2 Technical requirements

**Published — for a listed connector, Meta asks for documents, not a spec.** The guidelines ask a business to give the endpoint, how authentication is set up, which scopes it requests, and the credentials Muse must have to connect, such as an API key or OAuth client credentials. They also ask that the API or MCP documentation cover setup steps, inputs and outputs, which tools read and which write, which are marked sensitive, permissions, errors, rate limits, side effects and how status is handled.
Source: https://platform.muse.ai/docs ("Connector guidelines", undated).

**Published — MCP servers count.** The terms define a **Connector** to include MCP servers, plug-ins, actions, connectors and other integrations.
Source: https://platform.muse.ai/terms (Effective September 18, 2026).

**Published — read-only option.** The guidelines say that when OAuth is used to connect to a user's account, the business should, where it can, let users limit Muse to **Read Only** permissions. (guidelines)

**Published — sign-in not always required.** The guidelines ask businesses that offer guest checkout to support it, so users do not always have to sign in to pay. (guidelines)

**Published — Poppy discovery.** The Poppy launch post says a file named `poppy.json` tells personal agents what a business offers and the ways to reach it: its website, its APIs or MCP server, or its own agent. (https://muse.ai/blog/poppy-personal-agent-protocol, November 13, 2026). The protocol site says the organization is identified by a document at `/.well-known/poppy.json`, and standard OAuth metadata points to where sign-in happens. It also says the personal agent adds a signed header to each API call and conversation request, using a short-lived key (https://personalagentprotocol.org/, undated).

**Not found.** MCP transport, protocol revision, OAuth client registration method, PKCE, redirect URIs, published IP ranges, timeouts. None of Meta's pages I read states any of these for Muse.

### 4.3 What can be shown in chat

**Published — approval dialogs are drawn by the client, not the conversation.** The safety blog says the dialog appears to the user in the client's own interface, rather than inside the chat with Muse. (safety blog)

**Published — the user can watch the browser.** The safety blog says users can watch what Muse does in the browser and can take control whenever they want. (safety blog)

**Not found.** Any support for MCP Apps, widgets or cards supplied by a connector. How images, files or links from a connector are shown. What the user sees versus only the model.

### 4.4 Approvals

**Published — defaults and choices for listed connectors.** The guidelines say that for now, reads and writes through platform connectors start at **Ask on first use**, and users may choose **Always allow** for non-sensitive tools. Read and non-sensitive write: **Allow once · Always allow · Deny**. Sensitive write: asked **Every use**, with the choices **Allow once · Deny**. The guidelines add that a sensitive write can never be set to **Always allow**, whether in Settings or through a saved permission. (guidelines)

**Published — Meta classifies the tools, not the server.** The guidelines say that during review Meta reads the documentation and sorts each tool into **Read**, **Write** or **Sensitive write**. They say tool annotation in the portal is coming soon. (guidelines). So MCP annotations are not stated to be honoured.

**Published — a changed detail needs a new approval.** The guidelines say that if any detail, such as the price, recipient or scope, changes after a write has been approved, a fresh approval of the new write must be required. (guidelines)

**Published — user-facing summary.** The help article says that by default Muse will not carry out many important actions, such as sending an email, unless the user approves. It adds that many Connectors can be configured so Muse can only fetch data and cannot act. (help article)

**Published — grant types.** The safety blog says Muse can obtain permission that is one-time, limited to a session or a task, limited in time, or perpetual. (safety blog)

**Third-party — custom connectors.** parallel.ai says that in Settings a user can keep a connector read-only, make every action need approval, or allow it.

**Not found.** A Meta page stating approval defaults for custom connectors. MCP elicitation.

### 4.5 Commerce rules

**Published — listed connectors are expected to finish the sale.** The guidelines say that if a service supports booking, purchasing or scheduling, its connector should carry out those tasks fully. It should handle search, availability, price and terms, authorization, confirmation, and checkout when needed. They add that sending the user off to complete the whole checkout fails the completion requirement. (guidelines). This is the reverse of OpenAI's rule for listed plugins.

**Published — a payment is always a sensitive write.** The guidelines give an example: a booking that includes payment counts as a sensitive write, so the user picks **Allow once** or **Deny**. (guidelines)

**Published — disclosure before commitment.** The guidelines say that before the user commits, tools should return every relevant detail, for example the seller, the full price and its currency, any recurring charges, key terms and the cancellation or refund policy. They also say no fees, tips, products or subscriptions may be added without authorization. (guidelines)

**Published — recurring charges need notice.** The connector terms prohibit not revealing material terms before a user makes a financial commitment. Their examples are signing users up for recurring charges, turning trials into paid plans, or completing non-refundable transactions, without clear notice of the cost, how often it is charged, cancellation terms and penalties. (connector terms). Subscriptions are therefore regulated, not banned.

**Published — advertising must be labelled.** The guidelines say ads, sponsored results and commercial relationships that sway recommendations must carry a label. (guidelines). Unlike OpenAI, Anthropic and Google, the page does not ban advertising.

**Published — no money movement for now.** The guidelines say Meta allows Connectors with read access to financial data. For now, though, it is not approving new tools that move money, such as tools that place trade orders or move funds from one financial account to another. (guidelines)

**Published — prohibited.** The connector terms prohibit enabling real-money gambling. This includes content that encourages turning virtual goods into real-world money by redeeming or cashing them out. (connector terms)

**Published — native wallet.** The safety blog says Muse has a wallet that stores payment credentials in a compliant way. Its launch partner is Stripe Link, and Shop Pay is said to be coming soon. For each payment Muse issues a single-use card number, and every such event gets a human-in-the-loop approval. (safety blog). For businesses, the platform page says Meta has partnered with Stripe so they can easily accept payments with Link. (https://platform.muse.ai/, undated)

**Published — browser purchases.** The safety blog says that when a user shops on a site that already holds their payment credentials, the browser detects that it is on a checkout page. It then asks for a human-in-the-loop approval showing the exact purchase details, every time. (safety blog)

**Not found.** A rule separating physical from digital goods. Commerce rules for custom connectors, beyond the user-side terms in 4.8.

### 4.6 Directory and listing

**Published — it exists.** The platform page describes two steps. At **Submit for review**, Meta checks the connector against functional, security and legal requirements and runs end-to-end testing. At **Appear in the directory**, approved connectors become findable in Muse, and editors consider connectors for featured placement. (platform.muse.ai)

**Published — review is required before listing.** The connector terms say a business must submit its Connector, plus any information Meta reasonably asks for, for review before offering the Connector through Muse. They also say Meta may refuse, suspend, disable or remove a Connector at any moment and for any reason. (connector terms)

**Published — the bar a business must clear.** The guidelines note that Muse can already browse websites, so a connector must do better than the browser experience. They say a wrapper around public pages, or only a list of links, is not enough. (guidelines)

**Published — what to submit.** Business verification, a data processing questionnaire, credentials and tool documentation, and a test account set aside for reviewers so they can connect to the service and try every submitted tool. For transaction tools, the business must describe a way to test checkout that involves no real charges. (guidelines)

**Published — three review stages.** "Risk assessment", "Tool review" (approving the connector does not extend to tools left unapproved) and "End-to-end QA". The guidelines add that meeting them does not guarantee approval. (guidelines)

**Published — how a listed connector gets suggested.** The guidelines say approved connectors can be found by the Muse agent and under **Settings > Connectors**. As more users connect and get value from a connector, more people find it. They call featuring a separate editorial decision. (guidelines)

**Published — data limits.** The guidelines forbid secondary uses of this data. A business may not sell the data, train models on it, use it for advertising or profile building that is unrelated, or infer sensitive characteristics from it. (guidelines)

**Published — a separate programme for Meta AI.** The page asks developers to sign up for early access so they can build and test a connector. That access includes connector developer tools: Model Context Protocol (MCP) and the AI Developer Center UI. This page is about "Meta AI Connectors", the assistant on AI glasses, in the Meta AI app and on the web, not Muse. (https://dev.meta.ai/products/connectors, undated)

### 4.7 How updates propagate

**Published — tools are approved one by one.** The guidelines say Meta reviews every tool and approves only the ones that follow Muse policies. Approving a connector does not extend to tools that were not approved. (guidelines)

**Third-party — custom connectors are saved as a skill.** parallel.ai says the integration is stored as a skill that can be reused, so it is there in later conversations without doing the setup again. If so, a changed tool list would reach the user only when Muse rebuilds or re-reads it.

**Not found.** Any Meta page on tool-list caching, refresh or re-review after a server changes.

### 4.8 Terms on automated access to the consumer app

**Published — Muse terms incorporate Meta's terms.** The supplemental terms say that using Muse means agreeing to these Terms, the Meta Terms of Service, the Meta AI Terms of Service, plus any other terms and policies that apply.
Source: https://muse.ai/terms ("Muse Supplemental Terms of Service", Effective November 17, 2026).

**Published — Meta Terms of Service.** The terms say users may not use automated means to collect data from, or access, Meta's Products without prior permission. They also may not try to reach data they lack permission for. This holds whether or not the automated access or collection happens while logged in to a Facebook account.
Source: https://www.facebook.com/legal/terms (Effective January 1, 2025).

**Published — Muse terms, on what a user may make Muse do.** Users may not use Muse to break, bypass or get around another party's technical protections, access controls, security or terms of service, for example by getting past paywalls or CAPTCHAs. They may not run chained or sequenced automated actions over several systems or platforms so as to hide their automated nature from the people affected. They may not collect data or content in bulk or at scale from any site, app or online service, whether by scraping, crawling, harvesting or other means. They may not make Muse accounts automatically or in large numbers. The arbitration section mentions attempts to interfere with the Service or to use it in unauthorized ways, giving automated ways as an example.

**Published — robots.txt, generic agents.** https://muse.ai/robots.txt opens with a notice that automated collection of data on Muse is prohibited without Muse's express written permission, and then only for the limited purpose that permission covers. For generic agents: `User-agent: * / Allow: /.well-known/ / Allow: /sitemap.xml / Disallow: /`. `ClaudeBot`, `GPTBot` and `Google-Extended` get "Disallow: /". `ChatGPT-User` and `Claude-User` are listed with disallows on app paths such as `/chat`, `/connectors`, `/approvals`, `/checkout/`, `/wallet/`.

**Verdict — prohibited without Meta's prior permission.** The Meta Terms of Service bar automated access or collection even when it is done while logged in, and the robots.txt notice repeats the ban.

**Not found — Meta's own agent on muse.ai.** No page I read says whether Muse's browser may operate muse.ai.

### 4.9 ChatGPT Dots

Not applicable to Muse.

---

## 5. Comparison table

| | ChatGPT | Claude | Gemini | Muse |
|---|---|---|---|---|
| Unlisted business can be added by the customer | Yes, "Add custom MCP server" | Yes, "Add custom connector" | Yes, "Add a custom app" | Yes, by asking Muse to build a "Custom Connector"; no URL form |
| Plans (published) | Business, Enterprise, Edu: full. Pro: "read/fetch". Free, Go, Plus: not found. Pages conflict | Free (one connector), Pro, Max, Ultra, Team, Enterprise | Personal Google account; no plan named | Free up to a usage limit |
| Regions (published) | States no geo restrictions | Not found | US only, 18+, English | In limited testing; not yet in every location |
| Where it is added | Web only | Web/desktop; mobile add not found | Web only | In chat |
| Where it then works | Not found for mobile | Web, desktop, mobile | Web and mobile app | Not found |
| Admin needed | Business: admins/owners only. Enterprise: RBAC | Team/Enterprise: Owner adds | Not available on work or school accounts | Not found |
| Transport | "SSE and streaming HTTP" | Streamable HTTP; legacy SSE being deprecated | Streamable HTTP only | Not found (third-party: streamable HTTP) |
| MCP revision named | Auth spec 2025-11-25 | Auth specs 2025-03-26, 2025-06-18, 2025-11-25 | Up to 2025-11-25 | Not found |
| Client registration | Static, CIMD, or DCR | CIMD, DCR, or own client | CIMD then DCR, or pre-registered | Not found |
| PKCE S256 | Required | Required | Mandatory for OAuth 2.1 | Not found |
| Redirect URI | `chatgpt.com/connector/oauth/{callback_id}` or `chatgpt.com/connector_platform_oauth_redirect` | `claude.ai/api/mcp/auth_callback` | `oauth-redirect.googleusercontent.com/r/*` and `/a/*` (plus sandbox, test) | Not found |
| Refresh tokens | Needs `offline_access` advertised | Rotate for public clients | Do not rotate | Not found |
| Published egress IPs | `openai.com/chatgpt-connectors.json`; mTLS client cert | `160.79.104.0/21`, `153.61.208.0/20` | Seven CIDR blocks; `User-Agent: Google` | Not found |
| Tool-call timeout | Not found | 240 seconds | Not found | Not found |
| Tools without sign-in | Yes: `securitySchemes` + `_meta["mcp/www_authenticate"]` | Yes: HTTP 401 on the call | Not found | Not found |
| Interactive UI | MCP Apps, plus `window.openai` extras | MCP Apps | MCP Apps (registered apps; custom not stated) | Not found |
| Model-only vs user-visible stated | Yes (`_meta` hidden from model) | Not found | Not found; `structuredContent` unsupported | Not found |
| Asks before a write | Yes, by default | Yes, unless "Always allow" | Yes, for any write action | Yes, "Ask on first use" |
| Always-allow | Per conversation only; app-level levels exist | Per tool, permanent | Not found | Yes, except sensitive writes |
| Annotations honoured | `readOnlyHint`; no hint = write | `readOnlyHint`, `destructiveHint` | `destructiveHint`, `openWorldHint` | Meta classifies tools itself |
| Elicitation | Documented | Not found | Not found | Not found |
| Listed: what may be sold | Physical goods only; no digital, no subscriptions, no upsell | No rule found; no autonomous money transfer; no ads | Checkout by link-out; no third-party ads; category lock | Connector should complete purchase; no money movement tools; ads must be labelled |
| Listed: checkout | External checkout required; payment sheet only for some marketplace partners | None found | UCP for some merchants, US | Stripe Link wallet; Shop Pay announced as coming soon |
| Custom: commerce rules | Not found | Not found | Not found | Not found |
| Directory | Yes, shared with Codex | Yes: Community by default, Verified by escalation | Yes, preview; apply for access | Yes, three-stage review |
| Suggested to users | Only "enhanced distribution", cannot be requested | "Suggested Connectors", automatic for every listing | `@name`, or Gemini uses it automatically | The Muse agent can discover approved connectors |
| Tool updates, custom | Manual "Refresh" | Manual "Refresh tools list" exists; caching not found | Not found ("Sync schema" in Developer Mode) | Not found |
| Tool updates, listed | Continuous review; new tools held until checks pass | Deploy; listing text needs reviewer | Frozen per version; new version needed | Each tool approved |
| Automating the logged-in web app | Prohibited where it extracts Output; otherwise unclear | Prohibited | Prohibited for `/app/` and `/chat/` | Prohibited without Meta's permission |
| Maker's own agent on its own app | Not found | Not found | Not found | Not found |

---

## 6. Open questions that only a live test can answer

**ChatGPT**
1. Can a Free, Go or Plus account add a custom MCP server today, and if so are write tools callable or only read tools?
2. On Pro, what does "read/fetch permissions" mean in practice: are tools without `readOnlyHint: true` hidden, or shown and refused?
3. Does a custom plugin added on web appear in the iOS, Android and desktop apps, and does its MCP Apps UI render there?
4. Does a mixed-auth custom server show the sign-in prompt in the chat when a protected tool is called, and is the call retried afterwards?
5. Is an image content block from a tool with no UI resource shown to the user?
6. Is a custom plugin available to a dot, and does the dot's background "proactive research" call its read-only tools without being asked?
7. What are the real tool-call timeout and result size limit?
8. Does OpenAI apply the listed-plugin commerce rules (physical goods only, no checkout links) to a custom plugin in any way, such as blocking links?

**Claude**
9. Can a custom connector be added from the iOS or Android app, or only used there?
10. How long is a tool list cached, and does "Refresh tools list" appear for every custom connector?
11. Does claude.ai respond to an MCP elicitation request, or ignore it?
12. With no annotations set, which tools prompt and which run silently?
13. Does a custom connector's MCP App render on mobile, and is it marked "Unverified"?
14. Is an image tool result shown to the user or only passed to the model?
15. Is there a cap on custom connectors on paid plans?

**Gemini**
16. Does a user-added custom app render MCP Apps UI, or only text?
17. Which redirect URI does a custom app use, and does Gemini use CIMD, DCR or neither for it?
18. Does a custom app with some unauthenticated tools work, and how is sign-in triggered later?
19. How does a custom app pick up changed tools: automatically, on reconnect, or never?
20. Is a paid Google AI plan or any feature flag (for example Spark access) needed to see "Custom apps"?
21. Does an SSE-only server fail outright?
22. Is the confirmation on a write shown every time, or can the user suppress it?

**Muse**
23. Given an MCP server URL that requires OAuth sign-in with dynamic client registration, can Muse complete the sign-in, and what redirect URI does it use?
24. Does a custom connector persist across conversations and devices, including WhatsApp?
25. What does the user see when a connector returns an image, a file or a link?
26. Does Muse read `/.well-known/poppy.json` on a business's domain unprompted, and does it prefer a listed MCP server there over browsing the site?
27. What approval prompts appear for a custom connector's write tools by default?
28. From which IP addresses and with which user agent does Muse call a server?

**All four**
29. Whether each maker's own browser agent will open and operate that maker's own consumer app. No page answers this for any of them.
