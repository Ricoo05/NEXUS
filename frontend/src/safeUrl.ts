/** Only a same-origin absolute path is allowed: "/exams/" yes; "//host", "/\host", "http://host", "javascript:" no. */
export function safeLocalPath(value: unknown, fallback: string): string {
  if (typeof value !== 'string') return fallback;
  if (!/^\/(?![/\\])/.test(value)) return fallback;
  if (/[\u0000-\u001f\s]/.test(value)) return fallback;
  return value;
}
