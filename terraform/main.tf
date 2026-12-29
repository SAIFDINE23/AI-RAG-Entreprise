# ============================================================
# Enterprise RAG Assistant — Terraform Infrastructure AWS
# ============================================================
# Provisionne :
#   - VPC + Subnet + Internet Gateway
#   - Security Group (22, 6443, 30443 restreints ; 30080 public)
#   - EC2 t3.medium (Ubuntu 24.04)
#   - Key Pair SSH
# ============================================================

terraform {
  required_version = ">= 1.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
    tls = {
      source  = "hashicorp/tls"
      version = "~> 4.0"
    }
    local = {
      source  = "hashicorp/local"
      version = "~> 2.0"
    }
  }
}

provider "aws" {
  region = var.aws_region
}

# ────────────────────────────────────────────────
# 1. VPC + Réseau
# ────────────────────────────────────────────────
resource "aws_vpc" "main" {
  cidr_block           = "10.0.0.0/16"
  enable_dns_hostnames = true
  enable_dns_support   = true

  tags = {
    Name    = "${var.project_name}-vpc"
    Project = var.project_name
  }
}

resource "aws_subnet" "public" {
  vpc_id                  = aws_vpc.main.id
  cidr_block              = "10.0.1.0/24"
  availability_zone       = "${var.aws_region}a"
  map_public_ip_on_launch = true

  tags = {
    Name    = "${var.project_name}-subnet-public"
    Project = var.project_name
  }
}

resource "aws_internet_gateway" "main" {
  vpc_id = aws_vpc.main.id

  tags = {
    Name    = "${var.project_name}-igw"
    Project = var.project_name
  }
}

resource "aws_route_table" "public" {
  vpc_id = aws_vpc.main.id

  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.main.id
  }

  tags = {
    Name    = "${var.project_name}-rt-public"
    Project = var.project_name
  }
}

resource "aws_route_table_association" "public" {
  subnet_id      = aws_subnet.public.id
  route_table_id = aws_route_table.public.id
}

# ────────────────────────────────────────────────
# 2. Security Group
# ────────────────────────────────────────────────
resource "aws_security_group" "rag_assistant" {
  name        = "${var.project_name}-sg"
  description = "Security group for RAG Assistant EC2"
  vpc_id      = aws_vpc.main.id

  # Administration : seulement depuis var.admin_cidr (SSH, API K3s, ArgoCD)
  ingress {
    description = "SSH"
    from_port   = 22
    to_port     = 22
    protocol    = "tcp"
    cidr_blocks = var.admin_cidr
  }

  ingress {
    description = "K3s API"
    from_port   = 6443
    to_port     = 6443
    protocol    = "tcp"
    cidr_blocks = var.admin_cidr
  }

  ingress {
    description = "ArgoCD NodePort"
    from_port   = 30443
    to_port     = 30443
    protocol    = "tcp"
    cidr_blocks = var.admin_cidr
  }

  # Application RAG (NodePort) : publique, l'ajout de documents exige ADMIN_API_KEY
  ingress {
    description = "RAG App NodePort"
    from_port   = 30080
    to_port     = 30080
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  # Egress (tout autorisé)
  egress {
    description = "Allow all outbound"
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = {
    Name    = "${var.project_name}-sg"
    Project = var.project_name
  }
}

# ────────────────────────────────────────────────
# 3. SSH Key Pair
# ────────────────────────────────────────────────
resource "tls_private_key" "ssh" {
  algorithm = "RSA"
  rsa_bits  = 4096
}

resource "aws_key_pair" "deployer" {
  key_name   = "${var.project_name}-key"
  public_key = tls_private_key.ssh.public_key_openssh

  tags = {
    Name    = "${var.project_name}-key"
    Project = var.project_name
  }
}

resource "local_file" "private_key" {
  content         = tls_private_key.ssh.private_key_pem
  filename        = "${path.module}/rag-assistant-key.pem"
  file_permission = "0600"
}

# ────────────────────────────────────────────────
# 4. EC2 Instance (Ubuntu 24.04, t3.medium, 4 Go RAM)
# ────────────────────────────────────────────────
data "aws_ami" "ubuntu" {
  most_recent = true
  owners      = ["099720109477"] # Canonical (Ubuntu)

  filter {
    name   = "name"
    values = ["ubuntu/images/hvm-ssd-gp3/ubuntu-noble-24.04-amd64-server-*"]
  }

  filter {
    name   = "virtualization-type"
    values = ["hvm"]
  }
}

resource "aws_instance" "rag_assistant" {
  ami           = data.aws_ami.ubuntu.id
  instance_type = var.instance_type
  key_name      = aws_key_pair.deployer.key_name

  subnet_id                   = aws_subnet.public.id
  vpc_security_group_ids      = [aws_security_group.rag_assistant.id]
  associate_public_ip_address = true

  root_block_device {
    volume_size           = 20
    volume_type           = "gp3"
    delete_on_termination = true
  }

  # Pas de user_data — Ansible gère toute la configuration
  # (évite les conflits dpkg lock au démarrage)

  tags = {
    Name    = "${var.project_name}-ec2"
    Project = var.project_name
  }
}

# ────────────────────────────────────────────────
# 5. Elastic IP (optionnel mais recommandé)
# ────────────────────────────────────────────────
resource "aws_eip" "rag_assistant" {
  instance = aws_instance.rag_assistant.id
  domain   = "vpc"

  tags = {
    Name    = "${var.project_name}-eip"
    Project = var.project_name
  }
}

# ────────────────────────────────────────────────
# 6. Ansible Inventory (généré automatiquement)
# ────────────────────────────────────────────────
resource "local_file" "ansible_inventory" {
  content = templatefile("${path.module}/inventory.tpl", {
    ec2_public_ip = aws_eip.rag_assistant.public_ip
    ssh_key_path  = abspath(local_file.private_key.filename)
  })
  filename = "${path.module}/../ansible/inventory.ini"
}
