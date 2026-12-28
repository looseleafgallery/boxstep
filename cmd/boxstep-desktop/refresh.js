// Keep the last good view on transport failure. The URL holds the selection
// even on a full browser reload, including the initially selected first card.
const button = document.querySelector("#refresh");
const stamp = document.querySelector("#stamp");
let timer;
function loaded() {
  const { agent, number } = document.querySelector("main").dataset;
  if (agent && number) history.replaceState(null, "", "?" + new URLSearchParams({ agent, number }));
  const time = new Date().toLocaleTimeString();
  stamp.textContent = "Read at " + time;
  clearTimeout(timer);
  timer = setTimeout(() => {
    stamp.textContent = "Stale · " + time;
  }, 30000);
}
button.onclick = async () => {
  button.disabled = true;
  stamp.textContent = "Reading…";
  try {
    const response = await fetch(location.href, { signal: AbortSignal.timeout(9000) });
    if (!response.ok) throw Error();
    const next = new DOMParser().parseFromString(await response.text(), "text/html").querySelector("main");
    if (!next) throw Error();
    const scroll = [...document.querySelectorAll("main section")].map((el) => el.scrollTop);
    document.querySelector("main").replaceWith(next);
    next.querySelectorAll("section").forEach((el, i) => (el.scrollTop = scroll[i]));
    loaded();
  } catch {
    clearTimeout(timer);
    stamp.textContent = "Stale · refresh failed";
  } finally {
    button.disabled = false;
  }
};
loaded();
