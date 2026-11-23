// External links used by the UI. Kept in one place so the assistant URL is not
// duplicated across components. This is a plain public URL — the assistant host holds
// any credentials on its own side; nothing secret lives in this app.

export const ASSISTANT_URL =
  "https://ogxitxutu2.execute-api.us-east-1.amazonaws.com/?chat=open";

// Every outbound link opens in a new tab without handing the target a handle on this
// window or referrer data.
export const EXTERNAL_LINK_PROPS = {
  target: "_blank",
  rel: "noopener noreferrer",
};