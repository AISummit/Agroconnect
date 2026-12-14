import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";

/**
 * Optional shared access code.
 *
 * Set ACCESS_CODE in the environment (or in .env) and every page asks for it
 * once; the browser then holds an httpOnly cookie. Leave ACCESS_CODE blank and
 * the gate is disabled, which is the default for local development.
 */
const PUBLIC_PATHS = ["/unlock", "/api/unlock"];
const COOKIE = "agro_access";

export function middleware(request: NextRequest) {
  const code = process.env.ACCESS_CODE;
  if (!code) return NextResponse.next();

  const { pathname } = request.nextUrl;
  if (PUBLIC_PATHS.some((path) => pathname === path || pathname.startsWith(`${path}/`))) {
    return NextResponse.next();
  }

  if (request.cookies.get(COOKIE)?.value === code) return NextResponse.next();

  const url = request.nextUrl.clone();
  url.pathname = "/unlock";
  url.search = "";
  if (pathname !== "/") url.searchParams.set("next", pathname);
  return NextResponse.redirect(url);
}

export const config = {
  matcher: ["/((?!_next/static|_next/image|favicon.ico).*)"],
};
