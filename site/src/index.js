// Placeholder until the range handler: every /media/* request goes straight to the static assets.
export default { fetch: (request, env) => env.ASSETS.fetch(request) };
