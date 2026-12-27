// Global enhancement. Apply after each subscription refresh.
function main(config, profileName) {
  const suffix = "@TAILNET@";
  const zone = "+." + suffix;
  const direct = "DOMAIN-SUFFIX," + suffix + ",DIRECT";
  config.rules = [direct].concat((config.rules || []).filter(r => r !== direct));
  const dns = config.dns || (config.dns = {});
  const policies = dns["nameserver-policy"] || (dns["nameserver-policy"] = {});
  policies[zone] = "system";
  const filters = dns["fake-ip-filter"] || [];
  const mode = dns["fake-ip-filter-mode"] || "blacklist";
  if (mode === "blacklist" || mode === "rule") {
    const bypass = mode === "rule" ? "DOMAIN-SUFFIX," + suffix + ",real-ip" : zone;
    dns["fake-ip-filter"] = [bypass].concat(filters.filter(r => r !== bypass));
  }
  return config;
}
