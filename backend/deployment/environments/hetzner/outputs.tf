output "workload_ip" {
  value       = hcloud_server.workload.ipv4_address
  description = "Public IP of the scrapeme-workload node"
}

output "lb_ip" {
  value       = data.hcloud_load_balancer.zysk.ipv4
  description = "Shared zysk load balancer IP"
}

output "staging_api_url" {
  value = "http://scrapeme-staging-api.${data.hcloud_load_balancer.zysk.ipv4}.sslip.io"
}

output "prod_api_url" {
  value = "http://scrapeme-prod-api.${data.hcloud_load_balancer.zysk.ipv4}.sslip.io"
}

output "grafana_url" {
  value = "http://scrapeme-grafana.${data.hcloud_load_balancer.zysk.ipv4}.sslip.io"
}

output "volume_ids" {
  value = {
    staging_postgres = hcloud_volume.staging_postgres.id
    prod_postgres    = hcloud_volume.prod_postgres.id
  }
  description = "Hetzner Volume IDs (for mount commands via scsi-0HC_Volume_<id>)"
}
