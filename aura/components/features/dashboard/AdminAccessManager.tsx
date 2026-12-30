"use client"

import React, { useState, useEffect, useCallback } from "react"
import { Plus, Trash2, Loader2 } from "lucide-react"
import { ErrorNotice, SectionHeading, SurfaceCard } from "@/components/ui/aura-primitives"
import { inputClass, labelClass } from "@/components/ui/fields"
import { Button } from "@/components/ui/button"
import { RowsSkeleton } from "@/components/ui/skeleton"
import { FieldError } from "@/components/ui/field-error"
import { useFieldErrors } from "@/hooks/use-field-errors"
import { getErrorMessage, toastError, toastSuccess } from "@/lib/toast"

interface AdminUser {
  email: string
  erp_id: string
  role?: string
  dept: string | null
  created_at: string | null
  has_admin_staff_binding: boolean
}

export function AdminAccessManager() {
  const [admins, setAdmins] = useState<AdminUser[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const [email, setEmail] = useState("")
  const [erpId, setErpId] = useState("")
  const [submitting, setSubmitting] = useState(false)
  const { show, clearEdited, field, error: fieldError } = useFieldErrors<"email">()
  const [revokingEmail, setRevokingEmail] = useState<string | null>(null)

  const fetchAdmins = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const res = await fetch("/api/admin/users/access")
      if (!res.ok) {
        const errData = await res.json()
        throw new Error(errData.error || "Failed to fetch admin users")
      }
      const data = await res.json()
      setAdmins(data.admins || [])
    } catch (err) {
      const msg = getErrorMessage(err, "Failed to load admin users.")
      setError(msg)
      toastError(msg)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    fetchAdmins()
  }, [fetchAdmins])

  const handleGrant = async (e: React.FormEvent) => {
    e.preventDefault()
    const address = email.trim()
    if (!show({
      email: !address ? "Enter the person's email."
        : !/^\S+@\S+\.\S+$/.test(address) ? "Enter a full email, like name@dau.ac.in." : undefined,
    })) return

    setSubmitting(true)
    setError(null)

    try {
      const body: { email: string; erp_id?: string } = { email: email.trim().toLowerCase() }
      if (erpId.trim()) {
        body.erp_id = erpId.trim()
      }

      const res = await fetch("/api/admin/users/access", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      })

      const data = await res.json()
      if (!res.ok) {
        throw new Error(data.error || "Failed to grant admin access")
      }

      toastSuccess(`${body.email} is an admin now. It shows up for them within a couple of minutes.`)
      setEmail("")
      setErpId("")
      await fetchAdmins()
    } catch (err) {
      const msg = getErrorMessage(err, "That did not work. Try again.")
      setError(msg)
      toastError(msg)
    } finally {
      setSubmitting(false)
    }
  }

  const handleRevoke = async (targetEmail: string) => {
    setRevokingEmail(targetEmail)
    setError(null)

    try {
      const res = await fetch("/api/admin/users/access", {
        method: "DELETE",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: targetEmail }),
      })

      const data = await res.json()
      if (!res.ok) {
        throw new Error(data.error || "Failed to revoke admin access")
      }

      toastSuccess(`${targetEmail} is no longer an admin`)
      await fetchAdmins()
    } catch (err) {
      const msg = getErrorMessage(err, "That did not work. Try again.")
      setError(msg)
      toastError(msg)
    } finally {
      setRevokingEmail(null)
    }
  }

  return (
    <SurfaceCard>
      <SectionHeading title="Admins" subtitle="Everyone here can open this page and change what it controls." className="mb-5" />

      {error && <ErrorNotice className="mb-4">{error}</ErrorNotice>}

      <div className="grid grid-cols-1 gap-6 md:grid-cols-3">
        <div className="md:order-2 md:border-l md:border-border md:pl-6">
          <h3 className="mb-3 text-sm font-semibold text-foreground">Add an admin</h3>
          <form noValidate onChange={clearEdited} onSubmit={handleGrant} className="flex flex-col gap-4">
            <div className="flex flex-col gap-1.5">
              <label htmlFor={field("email").id} className={labelClass}>
                Email
              </label>
              <input
                {...field("email")}
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="name@dau.ac.in"
                required
                className={inputClass}
              />
              <FieldError {...fieldError("email")} />
            </div>

            <div className="flex flex-col gap-1.5">
              <label htmlFor="admin-erp" className={labelClass}>
                ERP ID (optional)
              </label>
              <input
                id="admin-erp"
                type="text"
                value={erpId}
                onChange={(e) => setErpId(e.target.value)}
                placeholder="FAC001"
                className={inputClass}
              />
              <span className="text-2xs text-aura-slate leading-normal font-sans">
                Needed for faculty and staff. For students it is read from the email.
              </span>
            </div>

            <Button className="w-full"
              type="submit"
              disabled={submitting}
             
            >
              {submitting ? <Loader2 className="size-3.5 animate-spin" /> : <Plus aria-hidden="true" />}
              Add admin
            </Button>
          </form>
        </div>

        <div className="md:order-1 md:col-span-2">
          {loading ? (
            <RowsSkeleton label="Loading admin users…" rows={3} className="p-0" />
          ) : admins.length === 0 ? (
            <p className="rounded-xl bg-muted px-4 py-6 text-center text-sm text-aura-slate">No admins yet.</p>
          ) : (
            <ul className="divide-y divide-border rounded-xl border border-border">
              {admins.map((admin) => (
                <li key={admin.email} className="flex items-center justify-between gap-3 py-3 pl-4 pr-2">
                  <div className="min-w-0 flex-1 flex flex-col gap-1">
                    <span className="truncate text-sm font-medium text-foreground">
                      {admin.email}
                    </span>
                    <div className="flex flex-wrap items-center gap-3 text-2xs text-aura-slate font-sans">
                      <span>{admin.erp_id}</span>
                      {admin.role === "student" && <span>Also a student</span>}
                      {admin.dept && <span>{admin.dept}</span>}
                    </div>
                  </div>
                  <Button variant="ghost" size="icon" className="ml-4 hover:text-destructive"
                    onClick={() => handleRevoke(admin.email)}
                    disabled={revokingEmail === admin.email}
                    aria-label={`Remove ${admin.email} as admin`}
                   
                  >
                    {revokingEmail === admin.email ? (
                      <Loader2 className="size-4 animate-spin" />
                    ) : (
                      <Trash2 className="size-4" />
                    )}
                  </Button>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </SurfaceCard>
  )
}
