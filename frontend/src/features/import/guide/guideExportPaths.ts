/**
 * Where to click to export contacts from each program, for the guide "Så samlar du
 * ihop dina kunduppgifter" (#56). The click-paths themselves are catalog strings
 * (`imports.guide.export.*Path`) in the Swedish names of each program's menus. Update
 * them there when a program changes its menus, and check them against the current
 * Swedish UI. Screenshots, if ever added, show fictional data only.
 */
export const GUIDE_EXPORT_PATHS = [
  {
    id: 'outlookClassic',
    titleKey: 'imports.guide.export.outlookClassic',
    pathKey: 'imports.guide.export.outlookClassicPath',
  },
  {
    id: 'outlookNew',
    titleKey: 'imports.guide.export.outlookNew',
    pathKey: 'imports.guide.export.outlookNewPath',
  },
  {
    id: 'google',
    titleKey: 'imports.guide.export.google',
    pathKey: 'imports.guide.export.googlePath',
  },
  {
    id: 'excel',
    titleKey: 'imports.guide.export.excel',
    pathKey: 'imports.guide.export.excelPath',
  },
] as const;
