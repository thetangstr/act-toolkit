// Runs the desk's /webmcp.js against a stub model context and reports what it registered and returned.
const {readFileSync} = require("node:fs");
const {runInNewContext} = require("node:vm");

const {script, src, mode, token} = JSON.parse(readFileSync(0, "utf8"));
const tools = [];
let ready = Promise.resolve();
const modelContext = {
  registerTool(tool, options) { tools.push(tool); return Promise.resolve(); },
  waitForToolsUntil(promise) { ready = promise; },
};
const endpoints = new Set();
let withToken = true;
const pageFetch = (url, init) => {
  endpoints.add(String(url));
  const headers = withToken ? {...init.headers, Authorization: `Bearer ${token}`} : init.headers;
  return fetch(url, {...init, headers});
};
runInNewContext(script, {
  document: {currentScript: {src}, ...(mode === "document" ? {modelContext} : {})},
  navigator: mode === "navigator" ? {modelContext} : {},
  fetch: pageFetch, URL,
});

(async () => {
  await ready;
  const tool = (name) => tools.find((entry) => entry.name === name);
  const signal = new AbortController().signal;
  const offerings = await tool("offerings").execute({}, {signal});
  withToken = false;
  const refused = await tool("offerings").execute({}, {signal}).then(() => null, (error) => error.message);
  process.stdout.write(JSON.stringify({
    names: tools.map((entry) => entry.name),
    consequential: tools.filter((entry) => entry.annotations.consequentialHint).map((entry) => entry.name),
    endpoints: [...endpoints], offerings, refused,
  }));
})().catch((error) => { console.error(error); process.exit(1); });
