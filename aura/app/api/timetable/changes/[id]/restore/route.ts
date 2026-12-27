import { forwardTimetableChange } from "@/lib/api/timetable-change"

/** Undo for removing a change: puts the caller's own override back. */
export async function POST(request: Request, { params }: { params: Promise<{ id: string }> }) {
  return forwardTimetableChange(request, (await params).id, "restore")
}
