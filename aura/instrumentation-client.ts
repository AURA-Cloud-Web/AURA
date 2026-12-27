import { watchForErrors } from "@/lib/error-watch"

if (process.env.NODE_ENV === "production") watchForErrors()
