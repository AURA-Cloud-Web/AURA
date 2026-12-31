/** This browser's own subscription to notifications, if it has one. */
export async function browserSubscription(): Promise<PushSubscription | null> {
  if (typeof navigator === "undefined" || !("serviceWorker" in navigator)) return null
  const registration = await navigator.serviceWorker.getRegistration()
  return (await registration?.pushManager?.getSubscription()) ?? null
}

const address = (subscription: PushSubscription) => `/api/push/subscribe?endpoint=${encodeURIComponent(subscription.endpoint)}`

/** Whether notifications to this browser belong to the person signed in. Unknown (null) when the server doesn't say. */
export async function subscriptionIsMine(subscription: PushSubscription): Promise<boolean | null> {
  try {
    const res = await fetch(address(subscription), { cache: "no-store" })
    const data = res.ok ? ((await res.json()) as { subscribed?: unknown }) : null
    return typeof data?.subscribed === "boolean" ? data.subscribed : null
  } catch {
    return null
  }
}

export async function forgetOnServer(subscription: PushSubscription, signal?: AbortSignal): Promise<void> {
  const res = await fetch(address(subscription), { method: "DELETE", signal })
  if (!res.ok) throw new Error("Failed to remove push subscription")
}
