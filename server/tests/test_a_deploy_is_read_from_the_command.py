"""Whether a command puts something live.

2026-12-22: a product went live with chosen test files run instead of the areas that had changed.
Nothing could ask about the tests at that moment, because to the shell a deploy is a command like
any other.

Two mistakes are possible. One missed goes out unasked, as they all did. One seen where there is
none stops ordinary work, so looking at a deploy, building one and rehearsing one are not deploys.
Nothing here runs a command.
"""

from __future__ import annotations

import pytest

from kith.domain import deploys, shell_reading

PROJECT = "/work/shop"
FILES = {
    f"{PROJECT}/scripts/put_live.sh": "#!/bin/bash\nset -e\ndocker build -t shop .\ndocker push registry.example.com/shop\n",
    f"{PROJECT}/scripts/build.sh": "#!/bin/bash\nset -e\nnpm run build\ntar czf shop.tgz dist\n",
    f"{PROJECT}/infra.py": (
        "import subprocess, sys\n"
        "def up():\n    subprocess.run(['terraform', 'apply', '-auto-approve'])\n"
        "def status():\n    subprocess.run(['terraform', 'show'])\n"
    ),
    f"{PROJECT}/manage.sh": (
        '#!/bin/bash\ncase "$1" in\n  up) kubectl apply -f k8s/ ;;\n  status) kubectl get pods ;;\nesac\n'
    ),
    f"{PROJECT}/careful_deploy.py": (
        "import argparse\np = argparse.ArgumentParser()\np.add_argument('--apply', action='store_true')\n"
    ),
    f"{PROJECT}/install.sh": "#!/bin/bash\ncp -r new/* /srv/shop/\nsystemctl restart shop\n",
    f"{PROJECT}/send.json": '{"commands": ["cd /srv/shop", "git pull", "systemctl restart shop"]}',
}


def found(command: str, folder: str = PROJECT) -> list[deploys.Deploy]:
    calls = shell_reading.read(command, folder=folder, home="/home/me", files=FILES.get)
    return deploys.read(calls, home="/home/me", files=FILES.get)


@pytest.mark.parametrize(
    "command",
    [
        # Scripts named for it.
        "./deploy.sh",
        "bash scripts/deploy.sh production",
        "./scripts/deploy-api.sh --yes",
        "python deploy.py api web",
        "python scripts/deploy_web.py --env prod",
        "scripts/release.sh 1.4.0",
        "./infra/ship.sh",
        "cd infra && ./deploy.sh api 2>&1 | tail -20",
        "nohup ./deploy.sh > /tmp/deploy.log 2>&1 &",
        "npm run build && ./deploy.sh",
        # Subcommands and targets.
        "make deploy",
        "make build deploy",
        "make -C infra deploy-api",
        "npm run deploy",
        "npm run deploy:prod",
        "pnpm release",
        "yarn deploy",
        "just deploy api",
        "./run deploy",
        "./run.sh deploy-prod",
        "./infra.py deploy",
        "bash deploy.sh",
        "bash -eo pipefail deploy.sh api",
        "bash -x -- deploy.sh",
        "python3 -u deploy.py",
        "python3 -X dev deploy.py",
        "deno run -A deploy.ts",
        "bun run deploy",
        "./infra.py deploy api",
        "python infra.py deploy",
        "fly deploy",
        "flyctl deploy --remote-only",
        "vercel --prod",
        "npx vercel deploy --prod",
        "netlify deploy --prod --dir dist",
        "npx wrangler deploy",
        "firebase deploy --only hosting",
        "railway up",
        "sam deploy --no-confirm-changeset",
        "npx cdk deploy ApiStack",
        "serverless deploy --stage prod",
        "gcloud run deploy api --image gcr.io/shop/api",
        "gcloud app deploy",
        "az webapp deploy --name shop",
        "git push heroku main",
        "kamal deploy",
        "supabase functions deploy pay",
        # The tools that put things in place.
        "terraform apply -auto-approve",
        "terraform -chdir=infra apply plan.out",
        "tofu apply",
        "pulumi up --yes",
        "kubectl apply -f k8s/",
        "kubectl -n shop rollout restart deployment/api",
        "kubectl set image deployment/api api=shop:12",
        "helm upgrade --install shop ./chart",
        "docker push registry.example.com/shop:latest",
        "docker buildx build --push -t registry.example.com/shop .",
        "docker stack deploy -c stack.yml shop",
        "aws ecs update-service --cluster shop --service api --force-new-deployment",
        "aws lambda update-function-code --function-name pay --zip-file fileb://pay.zip",
        "aws cloudformation deploy --stack-name shop --template-file t.yml",
        "aws s3 sync dist/ s3://shop-web --delete",
        "npm publish",
        "twine upload dist/*",
        "gh release create v1.4.0",
        "gh workflow run deploy.yml",
        "/usr/local/bin/terraform apply",
        "fastlane release",
        "for one in api web; do ./deploy.sh $one; done",
        "python - <<'PY'\nimport subprocess\nsubprocess.run(['./deploy.sh', 'api'])\nPY",
        # On a server.
        "ssh app.example.com 'docker run -d --name shop registry.example.com/shop:12'",
        "ssh app.example.com '/srv/shop/install.sh'",
        "ssh app.example.com 'cd /srv/shop && git pull && sudo systemctl restart shop'",
        "ssh app.example.com sudo systemctl restart shop",
        "ssh app.example.com 'cd /srv/shop && docker compose up -d --build'",
        "ssh app.example.com 'cd /srv/shop && ./deploy.sh'",
        "ssh app.example.com 'pm2 reload api'",
        "ssh app.example.com 'bash -s' < install.sh",
        "scp shop.tgz app.example.com:/tmp/ && ssh app.example.com 'tar xzf /tmp/shop.tgz -C /srv/shop && supervisorctl restart shop'",
        'aws ssm send-command --instance-ids i-0123 --document-name AWS-RunShellScript --parameters \'commands=["cd /srv/shop","git pull","systemctl restart shop"]\'',
        "aws ssm send-command --document-name AWS-RunShellScript --parameters file://send.json",
        "rsync -az --delete dist/ app.example.com:/srv/shop/",
        # Inside a script with another name, one level deep.
        "./scripts/put_live.sh",
        "bash manage.sh up",
    ],
)
def test_it_deploys(command):
    assert found(command), command


@pytest.mark.parametrize(
    "command",
    [
        # Looking.
        "./deploy.sh status",
        "./deploy.sh logs api",
        "./deploy.sh --help",
        "./deploy.sh --dry-run",
        "python deploy.py list",
        "python infra.py status",
        "bash manage.sh status",
        "make deploy-status",
        "make -n deploy",
        "npm run deploy:status",
        "fly status",
        "fly logs -a shop",
        "fly deploy --help",
        "vercel ls",
        "vercel logs shop",
        "vercel",
        "netlify status",
        "kubectl get deploy",
        "kubectl logs deploy/api",
        "kubectl describe deployment api",
        "kubectl rollout status deployment/api",
        "kubectl apply --dry-run=client -f k8s/",
        "kubectl diff -f k8s/",
        "helm list",
        "helm upgrade --install shop ./chart --dry-run",
        "terraform plan",
        "terraform init",
        "terraform show",
        "aws ecs describe-services --cluster shop",
        "aws ssm list-commands",
        'aws ssm send-command --document-name AWS-RunShellScript --parameters \'commands=["df -h","uptime"]\'',
        "aws s3 ls s3://shop-web",
        "aws s3 cp backup.sql s3://shop-backups/",
        "gh release list",
        "gh run list --workflow deploy.yml",
        "npm publish --dry-run",
        # On a server, changing nothing that runs.
        "ssh app.example.com uptime",
        "ssh app.example.com 'systemctl status shop'",
        "ssh app.example.com 'journalctl -u shop -n 100'",
        "ssh app.example.com 'cat /srv/shop/deploy.sh'",
        "ssh app.example.com 'docker compose ps'",
        "scp notes.txt app.example.com:",
        "rsync -az app.example.com:/srv/shop/logs/ logs/",
        "rsync -an dist/ app.example.com:/srv/shop/",
        # A program typed in, or named by a module: what follows is what it was given, not a script.
        "b=shop-deploy-0000-xx1; python3 - \"$b\" <<'PY'\nimport sys\nprint(sys.argv[1])\nPY",
        "python3 - deploy.sh <<'PY'\nprint('reads it')\nPY",
        "node - deploy <<'JS'\nconsole.log(1)\nJS",
        "bash -s -- shop-deploy-0000-xx1 <<'SH'\necho \"$1\"\nSH",
        "bash -s deploy <<'SH'\necho \"$1\"\nSH",
        "python3 -m json.tool deploy.json",
        # A file or a name given to a script, which is not a thing it was told to do.
        'DIR=/work/shop/out; python3 check_design.py "$DIR/page-shop-deploy.dc.html"',
        "python3 check_design.py page-deploy.html",
        "./measure.py deploy.log",
        "./copy_files.sh out/deploy",
        "./empty_bucket.py shop-deploy-0000-xx1",
        "make out/release.tar",
        # Only the word.
        "grep -rn deploy .",
        "grep deploy.sh README.md",
        "cat scripts/deploy.sh",
        "vim deploy.sh",
        "code deploy/",
        "ls deploy",
        "cd deploy && ls",
        "mkdir -p release",
        "chmod +x deploy.sh",
        "bash -n deploy.sh",
        "shellcheck deploy.sh",
        "git log --oneline -- deploy.sh",
        "git checkout release",
        "git commit -m 'deploy the api'",
        "git push origin main",
        "echo 'now run ./deploy.sh'",
        "pytest tests/test_deploy.py",
        "pytest tests/deploy",
        "python -m pytest -k deploy",
        "npx vitest run src/deploy",
        "ruff check deploy.py",
        "python scripts/release_notes.py",
        "./scripts/check-deploy.sh",
        "./scripts/deploy_config_lint.sh",
        "find . -name 'deploy*'",
        "npm install release-it",
        "tail -f deploy.log",
        "cargo build --release",
        "swift build -c release",
        "make release-notes",
        "ssh app.example.com 'cat /etc/init.d/start'",
        "ssh app.example.com 'docker run --rm alpine ls /srv'",
        "rsync -a dist/ nas.example.com:/volume1/backup",
        "./gradlew assembleRelease",
        # This machine, and building.
        "docker build -t shop .",
        "docker compose up -d",
        "docker push localhost:5000/shop",
        "kubectl --context minikube apply -f k8s/",
        "systemctl --user restart shop",
        "./scripts/build.sh",
        "npm run build",
        # One that only says what it would do until it is told to go ahead.
        "python careful_deploy.py",
    ],
)
def test_it_does_not_deploy(command):
    assert not found(command), command


def test_a_script_that_waits_for_a_go_ahead_deploys_when_it_gets_one():
    assert found("python careful_deploy.py --apply")


def test_it_says_where_the_deploy_belongs():
    """Which project is going out decides whose changes are asked about."""
    assert [one.folder for one in found("./deploy.sh")] == [PROJECT]
    assert [one.folder for one in found("bash /work/other/scripts/deploy.sh", "/work")] == [
        "/work/other/scripts"
    ]
    assert [one.folder for one in found("terraform -chdir=infra apply")] == [f"{PROJECT}/infra"]
    assert [one.folder for one in found("make -C server deploy")] == [f"{PROJECT}/server"]
    assert [one.folder for one in found("cd ui && vercel --prod")] == [f"{PROJECT}/ui"]
