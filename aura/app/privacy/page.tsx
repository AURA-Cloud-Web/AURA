import type { Metadata } from "next"
import { LegalPage } from "@/components/ui/legal-page"
import { PrivacyPolicyContent } from "@/components/features/settings/PrivacyPolicyContent"

export const metadata: Metadata = {
  title: "Privacy Policy · AURA",
  description:
    "How AURA (Dhirubhai Ambani University AI Assistant) collects, uses, protects, and deletes account and Google Calendar data.",
}

export default function PrivacyPolicyPage() {
  return (
    <LegalPage
      title="Privacy Policy"
      updated={{ iso: "2026-12-21", label: "21 December 2026" }}
      other={{ href: "/terms", label: "Terms of Service" }}
      intro={
        <>
          This Privacy Policy explains how AURA collects, uses, stores, and protects
          information when you use the AURA web application at{" "}
          <span className="font-medium text-foreground">aura-dau-web.vercel.app</span>, including
          optional Google Calendar integration.
        </>
      }
    >
      <PrivacyPolicyContent />
    </LegalPage>
  )
}
