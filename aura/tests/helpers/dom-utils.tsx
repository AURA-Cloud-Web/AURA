import { render, type RenderOptions } from "@testing-library/react"
import type { ReactElement } from "react"
import { DocumentViewerProvider } from "@/hooks/use-document-viewer"

export function renderWithDocumentViewer(ui: ReactElement, options?: Omit<RenderOptions, "wrapper">) {
  return render(ui, { wrapper: DocumentViewerProvider, ...options })
}
