export function DashboardSkeleton() {
  return (
    <div className="flex h-[100dvh] w-full bg-[#f5f8ff] p-6 md:p-8">
      <div className="mx-auto w-full max-w-5xl space-y-6">
        <div className="flex items-center justify-between">
          <div className="h-7 w-48 animate-pulse rounded-xl bg-[#dce6f7]" />
          <div className="h-9 w-28 animate-pulse rounded-xl bg-[#e6eefb]" />
        </div>
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
          <div className="h-96 animate-pulse rounded-2xl border border-[#dce6f7] bg-white lg:col-span-8" />
          <div className="h-72 animate-pulse rounded-2xl border border-[#dce6f7] bg-white lg:col-span-4" />
        </div>
      </div>
    </div>
  )
}
