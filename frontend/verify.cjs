const fs = require("node:fs");
const crypto = require("node:crypto");
const ts = require("typescript");
const esbuild = require("esbuild");

const file = "src/pages/DashboardOverview.tsx";
const source = fs.readFileSync(file, "utf8");
const originalHash = crypto
  .createHash("sha256")
  .update(source)
  .digest("hex");

// Find the last occurrence of ); and insert </section> before it
const lastSemiParen = source.lastIndexOf(');');
console.log("Last ); at position:", lastSemiParen);

const before = source.slice(0, lastSemiParen);
const after = source.slice(lastSemiParen);

// Insert </section> before );
const candidate = before + '\n</section>\n' + after;

console.log("\nOriginal SHA-256:", originalHash);
console.log("Candidate has </section>: ", candidate.includes('</section>'));

// Test original
try {
  const result = esbuild.transformSync(source, {
    loader: 'tsx',
    sourcefile: file
  });
  console.log("Original: PASS");
} catch (error) {
  console.log("Original: FAIL -", error.message.substring(0, 100));
}

// Test candidate
try {
  const result = esbuild.transformSync(candidate, {
    loader: 'tsx',
    sourcefile: file
  });
  console.log("Candidate: PASS");
} catch (error) {
  console.log("Candidate: FAIL -", error.message.substring(0, 100));
}

// TypeScript diagnostics
const sfOriginal = ts.createSourceFile(file, source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
const sfCandidate = ts.createSourceFile(file, candidate, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);

console.log("\nTypeScript original parse diagnostics:", sfOriginal.parseDiagnostics.length);
console.log("TypeScript candidate diagnostics:", sfCandidate.parseDiagnostics.length);

// Restore original file
fs.writeFileSync(file, source);
console.log("\nOriginal file restored");
