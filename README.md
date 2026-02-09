![jlt-header.png](jlt-header.png)
This project is a collection of 1,000 little things worth appreciating, from small comforts to simple everyday joys. It is a reminder to notice the moments that are easy to overlook but quietly make life better

Inspired by Nancy Vu and her page: [justlittlethings.net](https://justlittlethings.net/)

This bot sends one little thing daily to the subscribed users on Telegram

## Deployment (Ubuntu)
```bash
cd /home/ubuntu/JLTBot
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Copy service file:
```bash
sudo cp /home/ubuntu/JLTBot/deploy/JLTBot.service.example /etc/systemd/system/JLTBot.service
sudo systemctl daemon-reload
sudo systemctl enable JLTBot
sudo systemctl start JLTBot
sudo systemctl status JLTBot
```
