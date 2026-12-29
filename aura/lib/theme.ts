/** Switches between light and dark, and remembers it. */
export function toggleTheme() {
  const dark = document.documentElement.classList.toggle("dark")
  try {
    localStorage.setItem("aura-theme", dark ? "dark" : "light")
  } catch {
    // The current page still works when the browser disallows storage.
  }
}
