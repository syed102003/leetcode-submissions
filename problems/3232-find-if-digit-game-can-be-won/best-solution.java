class Solution {
    public boolean canAliceWin(int[] nums) {
        int n = nums.length;
        
        int sumarr = 0;
        int sumdd = 0;
        for(int i=0;i<nums.length;i++){
            if(nums[i]<=9){
              
                sumarr += nums[i];

            }else{
               
                sumdd += nums[i];
            }
        }
        return sumdd!=sumarr;
    }
}
