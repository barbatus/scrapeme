output "master_ip" {
  value = hcloud_server.master.ipv4_address
}

output "workload_ip" {
  value = hcloud_server.workload.ipv4_address
}

output "lb_ip" {
  value = hcloud_load_balancer.lb.ipv4
}

output "kubeconfig_path" {
  value = abspath("./kubeconfig.yaml")
}

output "staging_api_url" {
  value = "http://scrapeme-staging-api.${hcloud_load_balancer.lb.ipv4}.sslip.io"
}

output "prod_api_url" {
  value = "http://scrapeme-prod-api.${hcloud_load_balancer.lb.ipv4}.sslip.io"
}

output "grafana_url" {
  value = "http://scrapeme-grafana.${hcloud_load_balancer.lb.ipv4}.sslip.io"
}
