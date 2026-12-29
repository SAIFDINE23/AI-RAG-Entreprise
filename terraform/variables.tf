# ============================================================
# Terraform Variables
# ============================================================

variable "aws_region" {
  description = "Région AWS pour le déploiement"
  type        = string
  default     = "eu-west-3" # Paris
}

variable "project_name" {
  description = "Nom du projet (utilisé pour les tags et noms de ressources)"
  type        = string
  default     = "rag-assistant"
}

variable "instance_type" {
  description = "Type d'instance EC2 (t3.medium = 4 Go RAM, ~0.04€/h). t3.small (2 Go) est trop juste avec le reclassement."
  type        = string
  default     = "t3.medium"
}

variable "admin_cidr" {
  description = "Adresse(s) autorisée(s) pour SSH, l'API K3s et ArgoCD, ex. [\"82.12.34.56/32\"]. Pas de valeur par défaut : à choisir."
  type        = list(string)

  validation {
    condition     = !contains(var.admin_cidr, "0.0.0.0/0")
    error_message = "Ne pas ouvrir l'administration à tout Internet (0.0.0.0/0)."
  }
}
