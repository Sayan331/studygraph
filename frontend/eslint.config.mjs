import next from "eslint-config-next";

const config = [...next, { ignores: [".next/**", "node_modules/**", "test-results/**"] }];
export default config;
