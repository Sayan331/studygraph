// eslint.config.mjs - Next.js recommended rules (includes accessibility checks for JSX) with TypeScript.
import next from "eslint-config-next";

const config = [...next, { ignores: [".next/**", "node_modules/**", "test-results/**"] }];
export default config;
