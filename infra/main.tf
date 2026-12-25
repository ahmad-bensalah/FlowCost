module "billing" {
  source = "./modules/billing"
  providers = {
    aws           = aws
    aws.us_east_1 = aws.us_east_1
  }
  account_id         = var.account_id
  bucket             = var.export_bucket
  budget_monthly_usd = var.budget_monthly_usd
  budget_emails      = var.budget_emails
}

module "tagging" {
  source    = "./modules/tagging"
  target_id = var.tag_policy_target_id
}

module "site" {
  source       = "./modules/site"
  for_each     = var.sites
  site         = each.key
  kind         = each.value.kind
  customer     = each.value.customer
  sensors      = each.value.sensors
  s3_lifecycle = each.value.lifecycle
}

# Shared perception nodes: every site's tracking pods run here, split per namespace by the CUR.
resource "aws_eks_node_group" "perception" {
  cluster_name    = var.eks_cluster_name
  node_group_name = "perception"
  node_role_arn   = var.eks_node_role_arn
  subnet_ids      = var.eks_subnet_ids
  instance_types  = [var.eks_node_type]
  scaling_config {
    desired_size = var.eks_nodes
    min_size     = 1
    max_size     = var.eks_nodes * 2
  }
  tags = {
    site         = "shared"
    customer     = "shared"
    team         = "platform"
    cost_scaling = "per_sensor"
  }
}
