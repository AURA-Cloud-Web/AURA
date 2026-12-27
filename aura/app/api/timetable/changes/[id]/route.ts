import { forwardTimetableChange } from "@/lib/api/timetable-change"

/** Remove one of the caller's own timetable overrides — dashboard
 * counterpart to the chat undo_timetable_change tool. */
export async function DELETE(request: Request, { params }: { params: Promise<{ id: string }> }) {
  return forwardTimetableChange(request, (await params).id, "remove")
}
