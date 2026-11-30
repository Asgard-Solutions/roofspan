/* Linux stand-in for msi.dll with the documented signatures/semantics (DWORD/MSIHANDLE = unsigned long on LP64,
   wchar_t = ctypes.c_wchar). Used only to exercise the REAL ctypes argtypes/byref/buffer marshaling of msiapi.py. SIMULATED. */
#include <wchar.h>
#include <string.h>
typedef unsigned long DW; typedef unsigned long H; typedef unsigned int UINT;
static const wchar_t *UPG = L"{2B4DB236-63E2-4924-BC45-26B2EDE6D96F}";
static const wchar_t *PC = L"{1D047E28-EC86-432A-B03C-EC5BB86BA93C}";
static wchar_t LONGV[600];
static int open_handles = 0; static int rows_left = 0; static int ro_ok = 1;
static UINT put(const wchar_t *v, wchar_t *buf, DW *n) {
  size_t L = wcslen(v);
  if (*n < L + 1) { *n = L; return 234; }
  wcscpy(buf, v); *n = L; return 0;
}
UINT MsiEnumRelatedProductsW(const wchar_t *up, DW r, DW i, wchar_t *buf) {
  if (wcscmp(up, UPG)) return 259;
  if (i > 0) return 259;
  wcscpy(buf, PC); /* writes 38 chars + NUL = 39 */
  return 0;
}
UINT MsiGetProductInfoW(const wchar_t *pc, const wchar_t *prop, wchar_t *buf, DW *n) {
  if (wcscmp(pc, PC)) return 1605;
  if (!wcscmp(prop, L"VersionString")) return put(L"0.4.8", buf, n);
  if (!wcscmp(prop, L"PackageName")) return put(L"RoofSpanOffice-0.4.8.msi", buf, n);
  if (!wcscmp(prop, L"InstallSource")) {
    for (int k = 0; k < 599; k++) LONGV[k] = L'a' + (k % 26); LONGV[599] = 0; return put(LONGV, buf, n);
  }
  return 1608;
}
UINT MsiOpenDatabaseW(const wchar_t *p, const void *persist, H *ph) {
  if (persist != 0) ro_ok = 0;
  if (wcscmp(p, L"good.msi")) return 1620;
  *ph = 11; open_handles++; return 0;
}
UINT MsiDatabaseOpenViewW(H db, const wchar_t *sql, H *ph) {
  if (db != 11) return 6;
  *ph = 22; open_handles++; rows_left = 2; return 0;
}
UINT MsiViewExecute(H v, H r) { return (v == 22 && r == 0) ? 0 : 6; }
UINT MsiViewFetch(H v, H *ph) { if (!rows_left) return 259; rows_left--; *ph = 33; open_handles++; return 0; }
UINT MsiRecordGetStringW(H r, UINT f, wchar_t *buf, DW *n) { return r == 33 && f == 1 ? put(rows_left ? L"#cab1.cab" : L"row-two", buf, n) : 6; }
UINT MsiViewClose(H v) { return 0; }
UINT MsiCloseHandle(H h) { open_handles--; return 0; }
int shim_open_handles(void) { return open_handles; }
int shim_ro_ok(void) { return ro_ok; }
