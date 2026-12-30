import { Loader2 } from "lucide-react"
import { Button } from "@/components/ui/button"

/** The button under a list that has another page. */
export function LoadMore({
  loading,
  onClick,
  children = "Load more",
}: {
  loading: boolean
  onClick: () => void
  children?: React.ReactNode
}) {
  return (
    <Button variant="outline" className="mx-auto"
      onClick={onClick}
      disabled={loading}
      aria-busy={loading}
     
    >
      {loading && <Loader2 className="size-3 animate-spin" aria-hidden="true" />}
      {children}
    </Button>
  )
}
