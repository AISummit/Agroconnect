import { NextResponse } from "next/server";

/** Verifies the shared access code and sets an httpOnly cookie for the middle-ware gate. */
export async function POST(request: Request) {
  const expected = process.env.ACCESS_CODE;
  if (!expected) return NextResponse.json({ ok: true, protected: false });

  let code = "";
  try {
    const body = (await request.json()) as { code?: string };
    code = (body.code ?? "").trim();
  } catch {
    return NextResponse.json({ ok: false, error: "invalid_body" }, { status: 400 });
  }

  if (code !== expected) {
    return NextResponse.json({ ok: false, error: "invalid_code" }, { status: 401 });
  }

  const response = NextResponse.json({ ok: true });
  response.cookies.set("agro_access", expected, {
    httpOnly: true,
    sameSite: "lax",
    path: "/",
    maxAge: 60 * 60 * 24 * 30,
    secure: process.env.NODE_ENV === "production",
  });
  return response;
}
