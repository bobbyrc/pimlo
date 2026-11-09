# Lessons

- When the owner states a rule for one specific case (e.g. "the player name is pimlo"), write down
  exactly that rule. Do not extend it with "my call" rules for neighbouring cases (other names,
  nicknames) they didn't ask about; leave those unstated for the bot or builder to handle.
- Before picking the software that runs on one of the owner's machines (a model server, a service
  manager), check what is already installed there and ask which tool they use. Don't assume a new
  stack: aspen already ran LM Studio when the plan proposed PrismML's llama-server.
- Stopping an agent does not stop the background programs it launched. After stopping one, list
  processes for the commands it started (`ps -axo pid,ppid,etime,command | grep <module>`) and kill
  the orphans by PID. An orphaned experiment ran 90 minutes against aspen and skewed every timing
  taken meanwhile.
